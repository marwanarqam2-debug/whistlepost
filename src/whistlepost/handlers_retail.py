"""CLI handlers for station retail and cafe."""

from __future__ import annotations

import argparse
from typing import Any

from . import retail
from .errors import ValidationError
from .store import Store
from .values import parse_date, parse_money_cents


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _parse_lines(specs: list[str]) -> list[tuple[str, int]]:
    lines: list[tuple[str, int]] = []
    for spec in specs:
        code, sep, qty = spec.partition(":")
        if not sep or not qty.isdigit():
            raise ValidationError(
                f"invalid sale line {spec!r} (want PRODUCT:QTY, e.g. TEA:2)"
            )
        lines.append((code, int(qty)))
    return lines


def _product_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "product": retail.add_product(
            store,
            args.actor,
            code=args.code,
            name=args.name,
            category=args.category,
            station=args.station,
            price_cents=parse_money_cents(args.price),
            cost_cents=parse_money_cents(args.cost) if args.cost else 0,
            reorder_level=args.reorder_level,
        )
    }


def _product_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "products": retail.list_products(
            store,
            station=args.station,
            category=args.category,
            low_stock_only=args.low_stock,
            status=args.status,
        )
    }


def _product_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "product": retail.set_product_status(store, args.actor, args.code, args.status)
    }


def _product_reprice(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "product": retail.reprice_product(
            store,
            args.actor,
            args.code,
            price_cents=parse_money_cents(args.price),
        )
    }


def _receive(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "product": retail.receive_stock(
            store,
            args.actor,
            args.code,
            quantity=args.quantity,
            unit_cost_cents=(
                parse_money_cents(args.unit_cost) if args.unit_cost else None
            ),
            on=_on(args),
        )
    }


def _adjust(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "product": retail.adjust_stock(
            store,
            args.actor,
            args.code,
            delta=args.delta,
            reason=args.reason,
            wastage=args.wastage,
            on=_on(args),
        )
    }


def _sale(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "sale": retail.record_sale(
            store,
            args.actor,
            station=args.station,
            lines=_parse_lines(args.lines),
            member=args.member,
            payment_method=args.method,
            on=_on(args),
        )
    }


def _refund(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"sale": retail.refund_sale(store, args.actor, args.ref, on=_on(args))}


def _sales(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "sales": retail.list_sales(
            store,
            station=args.station,
            from_date=parse_date(args.from_date) if args.from_date else None,
            to_date=parse_date(args.to_date) if args.to_date else None,
        )
    }


def _cash_up(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "cash_up": retail.cash_up(
            store,
            args.actor,
            station=args.station,
            on=parse_date(args.date),
            counted_cents=parse_money_cents(args.counted),
            note=args.note or "",
        )
    }


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "retail": retail.retail_report(
            store,
            from_date=parse_date(args.from_date),
            to_date=parse_date(args.to_date),
        )
    }


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("shop", help="station retail and cafe")
    sub = cmd.add_subparsers(dest="shop_command", required=True)

    add = sub.add_parser("product-add", help="add a product at a station")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--category", choices=retail.CATEGORIES, required=True)
    add.add_argument("--station", required=True)
    add.add_argument("--price", required=True, help="e.g. 4.50")
    add.add_argument("--cost", help="unit cost, e.g. 1.20")
    add.add_argument("--reorder-level", type=int, default=0)
    add.set_defaults(handler=_product_add)

    listing = sub.add_parser("products", help="list products")
    listing.add_argument("--station")
    listing.add_argument("--category", choices=retail.CATEGORIES)
    listing.add_argument("--status", choices=("active", "retired"))
    listing.add_argument("--low-stock", action="store_true")
    listing.set_defaults(handler=_product_list)

    status = sub.add_parser("product-status", help="retire/reactivate a product")
    status.add_argument("code")
    status.add_argument("status", choices=("active", "retired"))
    status.set_defaults(handler=_product_status)

    reprice = sub.add_parser("reprice", help="change a product price")
    reprice.add_argument("code")
    reprice.add_argument("--price", required=True)
    reprice.set_defaults(handler=_product_reprice)

    receive = sub.add_parser("receive", help="receive a stock delivery")
    receive.add_argument("code")
    receive.add_argument("quantity", type=int)
    receive.add_argument("--unit-cost")
    receive.add_argument("--on")
    receive.set_defaults(handler=_receive)

    adjust = sub.add_parser("adjust", help="adjust stock (reason required)")
    adjust.add_argument("code")
    adjust.add_argument("delta", type=int, help="e.g. -3 or 5")
    adjust.add_argument("--reason", required=True)
    adjust.add_argument("--wastage", action="store_true")
    adjust.add_argument("--on")
    adjust.set_defaults(handler=_adjust)

    sale = sub.add_parser("sale", help="record a sale: PRODUCT:QTY ...")
    sale.add_argument("station")
    sale.add_argument("lines", nargs="+", help="e.g. TEA:2 GUIDE:1")
    sale.add_argument("--member", help="member code for 10% discount")
    sale.add_argument("--method", choices=retail.PAYMENT_METHODS, default="card")
    sale.add_argument("--on")
    sale.set_defaults(handler=_sale)

    refund = sub.add_parser("refund", help="refund a sale and restock")
    refund.add_argument("ref")
    refund.add_argument("--on")
    refund.set_defaults(handler=_refund)

    sales = sub.add_parser("sales", help="list sales")
    sales.add_argument("--station")
    sales.add_argument("--from", dest="from_date")
    sales.add_argument("--to", dest="to_date")
    sales.set_defaults(handler=_sales)

    cash = sub.add_parser("cash-up", help="count the till for a station/day")
    cash.add_argument("station")
    cash.add_argument("--date", required=True)
    cash.add_argument("--counted", required=True, help="e.g. 132.50")
    cash.add_argument("--note")
    cash.set_defaults(handler=_cash_up)

    report = sub.add_parser("report", help="takings, margin, wastage, variance")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
