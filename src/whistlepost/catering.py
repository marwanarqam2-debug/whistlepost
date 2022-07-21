"""Onboard catering pre-orders: the buffet car, booked ahead.

A pre-order hangs off a ticket booking and is built from the food
and drink products stocked at the station the train leaves from, so
what is promised is what the buffet can actually load. Lines
snapshot price and cost; paying takes the stock out of the station
till's inventory in the same transaction (a sale movement per line),
and cancelling before the day puts it back (a refund movement) with
a refund by notice. Nothing is ordered on the day itself: the buffet
needs the night before to bake, so orders close the day before
travel, and an allergy flag without a note saying what to avoid is
refused rather than guessed at.

On the day the order is prepared, then served at the station the
passenger chose along the route; a paid order nobody collects is a
no-show and the food, already made, is not refunded.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from datetime import date
from typing import Any

from .billing import next_code
from .errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
    conflict_or_validation,
)
from .line import check_journey_stations, get_station
from .mutations import check_transition, require_actor
from .retail import get_product, record_stock_movement
from .store import Store, lookup_code_or_id, now_iso
from .tickets import get_booking
from .trains import get_service
from .values import format_money, require_int_range, require_text

STATUSES = (
    "placed",
    "paid",
    "preparing",
    "served",
    "cancelled",
    "no_show",
)
PAYMENT_METHODS = ("cash", "card", "bank")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "placed": ("paid", "cancelled"),
    "paid": ("preparing", "cancelled", "no_show"),
    "preparing": ("served", "no_show"),
    "served": (),
    "cancelled": (),
    "no_show": (),
}
MAX_LINES = 20
MAX_QUANTITY_PER_LINE = 50


def get_order(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "catering_orders",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such catering order: {ref!r}")
    return row


def _lines(store: Store, order_id: int) -> list[dict[str, Any]]:
    rows = store.all(
        "SELECT l.*, p.code AS product_code, p.name AS product_name"
        " FROM catering_lines l JOIN products p ON p.id = l.product_id"
        " WHERE l.order_id = ? ORDER BY l.id",
        (order_id,),
    )
    return [
        {
            "product": row["product_code"],
            "name": row["product_name"],
            "quantity": row["quantity"],
            "unit_price_cents": row["unit_price_cents"],
            "line_total_cents": int(row["quantity"]) * int(row["unit_price_cents"]),
        }
        for row in rows
    ]


def _view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    booking = get_booking(store, int(row["booking_id"]))
    service = get_service(store, int(booking["service_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "booking": booking["reference"],
        "service": service["code"],
        "service_date": service["service_date"],
        "serve_station": get_station(store, int(row["serve_station_id"]))["code"],
        "lines": _lines(store, int(row["id"])),
        "total_cents": row["total_cents"],
        "total": format_money(int(row["total_cents"])),
        "status": row["status"],
        "allergy": bool(row["allergy"]),
        "dietary_notes": row["dietary_notes"] or None,
        "paid_cents": row["paid_cents"],
        "refund_cents": row["refund_cents"],
        "payment_method": row["payment_method"] or None,
    }


def _validate_lines(
    store: Store,
    service: dict[str, Any],
    lines: Sequence[tuple[str | int, int]],
) -> list[tuple[dict[str, Any], int]]:
    if not lines:
        raise ValidationError("a catering order needs at least one line")
    if len(lines) > MAX_LINES:
        raise ValidationError(f"at most {MAX_LINES} lines per order")
    seen: set[int] = set()
    validated: list[tuple[dict[str, Any], int]] = []
    for ref, quantity in lines:
        require_int_range(
            quantity, what="line quantity", low=1, high=MAX_QUANTITY_PER_LINE
        )
        product = get_product(store, ref)
        if product["id"] in seen:
            raise ValidationError(
                f"product {product['code']} appears twice; combine the lines"
            )
        seen.add(int(product["id"]))
        if product["category"] not in ("food", "drink"):
            raise ValidationError(
                f"{product['code']} is {product['category']};"
                " the buffet serves food and drink"
            )
        if product["status"] != "active":
            raise ConflictError(f"product {product['code']} is retired")
        if int(product["station_id"]) != int(service["from_station_id"]):
            station = get_station(store, int(product["station_id"]))["code"]
            origin = get_station(store, int(service["from_station_id"]))["code"]
            raise ValidationError(
                f"{product['code']} is stocked at {station};"
                f" {service['code']} loads catering at {origin}"
            )
        validated.append((product, quantity))
    return validated


def place_order(
    store: Store,
    actor: str | None,
    *,
    booking_ref: str | int,
    serve_station: str | int,
    lines: Sequence[tuple[str | int, int]],
    allergy: bool = False,
    dietary_notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if allergy:
        dietary_notes = require_text(dietary_notes, what="allergy note", max_len=300)
    with store.write():
        booking = get_booking(store, booking_ref)
        service = get_service(store, int(booking["service_id"]))
        if booking["status"] == "cancelled":
            raise ConflictError(f"booking {booking['reference']} is cancelled")
        if service["status"] in ("cancelled", "completed"):
            raise ConflictError(f"service {service['code']} is {service['status']}")
        travel = date.fromisoformat(service["service_date"])
        if on >= travel:
            raise ValidationError(
                f"catering orders close the day before travel"
                f" ({travel.isoformat()}); the buffet needs the night to bake"
            )
        serve = get_station(store, serve_station)
        board = get_station(store, int(service["from_station_id"]))
        # Serving at the origin itself is fine (collected on boarding).
        problems = [
            p
            for p in check_journey_stations(store, service, board, serve)
            if "are the same" not in p
        ]
        if problems:
            raise ValidationError("; ".join(problems))
        validated = _validate_lines(store, service, lines)
        total = sum(
            int(product["price_cents"]) * quantity for product, quantity in validated
        )
        code = next_code(store, "catering_orders", "CAT")
        try:
            order_id = store.execute(
                "INSERT INTO catering_orders (code, booking_id,"
                " serve_station_id, total_cents, allergy, dietary_notes,"
                " placed_on, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    booking["id"],
                    serve["id"],
                    total,
                    int(allergy),
                    dietary_notes.strip(),
                    on.isoformat(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"catering order code already exists: {code}"
            ) from exc
        for product, quantity in validated:
            store.execute(
                "INSERT INTO catering_lines (order_id, product_id, quantity,"
                " unit_price_cents, unit_cost_cents) VALUES (?, ?, ?, ?, ?)",
                (
                    order_id,
                    product["id"],
                    quantity,
                    product["price_cents"],
                    product["cost_cents"],
                ),
            )
        store.audit(
            actor,
            "catering.place",
            "catering_order",
            order_id,
            {"code": code, "total_cents": total},
        )
        return _view(store, get_order(store, order_id))


def list_orders(
    store: Store, *, status: str | None = None, on: date | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"unknown catering status: {status!r}")
    sql = (
        "SELECT o.* FROM catering_orders o"
        " JOIN bookings b ON b.id = o.booking_id"
        " JOIN services s ON s.id = b.service_id WHERE 1 = 1"
    )
    params: list[Any] = []
    if status is not None:
        sql += " AND o.status = ?"
        params.append(status)
    if on is not None:
        sql += " AND s.service_date = ?"
        params.append(on.isoformat())
    sql += " ORDER BY s.service_date, s.depart_min, o.id"
    return [_view(store, row) for row in store.all(sql, tuple(params))]


def show_order(store: Store, ref: str | int) -> dict[str, Any]:
    return _view(store, get_order(store, ref))


def pay_order(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    amount_cents: int,
    method: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Pay exactly; stock leaves the station shelves in the same write."""
    actor = require_actor(actor)
    if method not in PAYMENT_METHODS:
        raise ValidationError(f"payment method must be one of {PAYMENT_METHODS}")
    on = on or date.today()
    with store.write():
        row = get_order(store, ref)
        check_transition("catering order", row["status"], "paid", _TRANSITIONS)
        if amount_cents != int(row["total_cents"]):
            raise ConflictError(
                f"order {row['code']} totals"
                f" {format_money(int(row['total_cents']))};"
                " payment must be exact"
            )
        lines = store.all(
            "SELECT * FROM catering_lines WHERE order_id = ? ORDER BY id",
            (row["id"],),
        )
        for line in lines:
            product = get_product(store, int(line["product_id"]))
            if int(product["stock_qty"]) < int(line["quantity"]):
                raise ConflictError(
                    f"{product['code']} has {product['stock_qty']} in stock;"
                    f" order {row['code']} needs {line['quantity']}"
                )
        for line in lines:
            product = get_product(store, int(line["product_id"]))
            record_stock_movement(
                store,
                actor,
                product,
                kind="sale",
                quantity=-int(line["quantity"]),
                reason=f"catering {row['code']}",
                on=on,
            )
        store.execute(
            "UPDATE catering_orders SET status = 'paid', paid_on = ?,"
            " paid_cents = ?, payment_method = ? WHERE id = ?",
            (on.isoformat(), amount_cents, method, row["id"]),
        )
        store.audit(
            actor,
            "catering.pay",
            "catering_order",
            int(row["id"]),
            {"code": row["code"], "amount_cents": amount_cents},
        )
        return _view(store, get_order(store, int(row["id"])))


def refund_for(total_cents: int, *, days_before: int) -> int:
    """Cancel refund by notice: two days full, day before half."""
    if days_before >= 2:
        return total_cents
    if days_before == 1:
        return total_cents // 2
    return 0


def cancel_order(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_order(store, ref)
        check_transition("catering order", row["status"], "cancelled", _TRANSITIONS)
        booking = get_booking(store, int(row["booking_id"]))
        service = get_service(store, int(booking["service_id"]))
        travel = date.fromisoformat(service["service_date"])
        refund = 0
        if row["status"] == "paid":
            refund = refund_for(int(row["paid_cents"]), days_before=(travel - on).days)
            if on < travel:
                # Food not yet made goes back on the shelf.
                for line in store.all(
                    "SELECT * FROM catering_lines WHERE order_id = ?" " ORDER BY id",
                    (row["id"],),
                ):
                    product = get_product(store, int(line["product_id"]))
                    record_stock_movement(
                        store,
                        actor,
                        product,
                        kind="refund",
                        quantity=int(line["quantity"]),
                        reason=f"catering {row['code']} cancelled",
                        on=on,
                    )
        store.execute(
            "UPDATE catering_orders SET status = 'cancelled',"
            " cancelled_on = ?, refund_cents = ? WHERE id = ?",
            (on.isoformat(), refund, row["id"]),
        )
        store.audit(
            actor,
            "catering.cancel",
            "catering_order",
            int(row["id"]),
            {"code": row["code"], "refund_cents": refund},
        )
        return _view(store, get_order(store, int(row["id"])))


def set_order_status(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    status: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Preparing, served or no-show, on the travel day."""
    actor = require_actor(actor)
    if status not in ("preparing", "served", "no_show"):
        raise ValidationError(f"unknown catering outcome: {status!r}")
    on = on or date.today()
    with store.write():
        row = get_order(store, ref)
        check_transition("catering order", row["status"], status, _TRANSITIONS)
        booking = get_booking(store, int(row["booking_id"]))
        service = get_service(store, int(booking["service_id"]))
        travel = date.fromisoformat(service["service_date"])
        if on < travel:
            raise ValidationError(
                f"the train runs {travel.isoformat()};"
                f" orders cannot be {status} on {on.isoformat()}"
            )
        store.execute(
            "UPDATE catering_orders SET status = ?, closed_on = ? WHERE id = ?",
            (status, on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            f"catering.{status}",
            "catering_order",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _view(store, get_order(store, int(row["id"])))


def kitchen_list(store: Store, *, on: date) -> dict[str, Any]:
    """What the buffet must make for a day, aggregated by product."""
    orders = [
        order
        for order in list_orders(store, on=on)
        if order["status"] in ("paid", "preparing")
    ]
    totals: dict[str, dict[str, Any]] = {}
    for order in orders:
        for line in order["lines"]:
            entry = totals.setdefault(
                line["product"],
                {"product": line["product"], "name": line["name"], "quantity": 0},
            )
            entry["quantity"] += int(line["quantity"])
    return {
        "on": on.isoformat(),
        "orders": orders,
        "to_prepare": [totals[code] for code in sorted(totals)],
        "allergy_orders": [o["code"] for o in orders if o["allergy"]],
    }


def catering_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end precedes its start")
    rows = store.all(
        "SELECT o.* FROM catering_orders o"
        " JOIN bookings b ON b.id = o.booking_id"
        " JOIN services s ON s.id = b.service_id"
        " WHERE s.service_date BETWEEN ? AND ? ORDER BY o.id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_status: dict[str, int] = {status: 0 for status in STATUSES}
    collected = refunds = margin = 0
    items = 0
    for row in rows:
        by_status[row["status"]] += 1
        collected += int(row["paid_cents"])
        refunds += int(row["refund_cents"])
        if row["status"] in ("paid", "preparing", "served", "no_show"):
            for line in store.all(
                "SELECT * FROM catering_lines WHERE order_id = ?", (row["id"],)
            ):
                items += int(line["quantity"])
                margin += int(line["quantity"]) * (
                    int(line["unit_price_cents"]) - int(line["unit_cost_cents"])
                )
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "orders": len(rows),
        "by_status": [
            {"status": status, "orders": by_status[status]} for status in STATUSES
        ],
        "items": items,
        "collected_cents": collected,
        "refunds_cents": refunds,
        "net_cents": collected - refunds,
        "gross_margin_cents": margin,
        "allergy_orders": sum(1 for row in rows if row["allergy"]),
    }
