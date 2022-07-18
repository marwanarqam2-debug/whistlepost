"""Station retail and cafe: products, stock, sales and the till.

Each product lives at the station that sells it, so a sale can only
draw on stock that is actually there. Sale lines snapshot price and
cost, so repricing never rewrites history and margin reporting stays
honest. Members in date get 10% off — a lapsed member is refused
rather than silently charged full price, so staff notice. Every stock
change (delivery, adjustment, wastage, sale, refund) leaves a
movement row. Cashing up compares the day's cash sales at a station
with what was counted, once per station per day.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any

from . import membership
from .billing import next_code
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import format_money, normalize_code, require_int_range, require_text

CATEGORIES = ("retail", "book", "model", "clothing", "food", "drink")
PAYMENT_METHODS = ("card", "cash")
MEMBER_DISCOUNT_PERCENT = 10


def get_product(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(store, "products", "code", ref, normalize=normalize_code)
    if row is None:
        raise NotFoundError(f"no such product: {ref!r}")
    return row


def _product_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "category": row["category"],
        "station": get_station(store, row["station_id"])["code"],
        "price_cents": row["price_cents"],
        "price": format_money(row["price_cents"]),
        "cost_cents": row["cost_cents"],
        "stock_qty": row["stock_qty"],
        "reorder_level": row["reorder_level"],
        "low_stock": row["stock_qty"] <= row["reorder_level"],
        "status": row["status"],
    }


def add_product(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    category: str,
    station: str | int,
    price_cents: int,
    cost_cents: int = 0,
    reorder_level: int = 0,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="product code")
    name = require_text(name, what="product name", max_len=120)
    if category not in CATEGORIES:
        raise ValidationError(f"category must be one of {CATEGORIES}: {category!r}")
    require_int_range(price_cents, what="price cents", low=1, high=100_000_000)
    require_int_range(cost_cents, what="cost cents", low=0, high=100_000_000)
    require_int_range(reorder_level, what="reorder level", low=0, high=100_000)
    with store.write():
        station_row = get_station(store, station)
        if store.one("SELECT id FROM products WHERE code = ?", (code,)):
            raise ConflictError(f"product {code} already exists")
        product_id = store.execute(
            "INSERT INTO products (code, name, category, station_id,"
            " price_cents, cost_cents, reorder_level, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                category,
                station_row["id"],
                price_cents,
                cost_cents,
                reorder_level,
                now_iso(),
            ),
        )
        store.audit(actor, "product.add", "product", product_id, {"code": code})
        return _product_view(store, get_product(store, product_id))


def set_product_status(
    store: Store, actor: str | None, ref: str | int, status: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    if status not in ("active", "retired"):
        raise ValidationError(f"unknown product status: {status!r}")
    with store.write():
        product = get_product(store, ref)
        if product["status"] == status:
            raise ConflictError(f"product {product['code']} is already {status}")
        store.execute(
            "UPDATE products SET status = ? WHERE id = ?", (status, product["id"])
        )
        store.audit(
            actor,
            "product.status",
            "product",
            product["id"],
            {"from": product["status"], "to": status},
        )
        return _product_view(store, get_product(store, product["id"]))


def reprice_product(
    store: Store, actor: str | None, ref: str | int, *, price_cents: int
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(price_cents, what="price cents", low=1, high=100_000_000)
    with store.write():
        product = get_product(store, ref)
        store.execute(
            "UPDATE products SET price_cents = ? WHERE id = ?",
            (price_cents, product["id"]),
        )
        store.audit(
            actor,
            "product.reprice",
            "product",
            product["id"],
            {"from_cents": product["price_cents"], "to_cents": price_cents},
        )
        return _product_view(store, get_product(store, product["id"]))


def _move_stock(
    store: Store,
    actor: str,
    product: dict[str, Any],
    *,
    kind: str,
    quantity: int,
    unit_cost_cents: int | None,
    reason: str,
    on: date,
) -> None:
    new_qty = int(product["stock_qty"]) + quantity
    if new_qty < 0:
        raise ConflictError(
            f"product {product['code']} has {product['stock_qty']} in stock;"
            f" cannot move {quantity}"
        )
    store.execute(
        "UPDATE products SET stock_qty = ? WHERE id = ?",
        (new_qty, product["id"]),
    )
    store.execute(
        "INSERT INTO product_movements (product_id, kind, quantity,"
        " unit_cost_cents, reason, on_date, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            product["id"],
            kind,
            quantity,
            unit_cost_cents,
            reason,
            on.isoformat(),
            now_iso(),
        ),
    )
    store.audit(
        actor,
        f"product.{kind}",
        "product",
        product["id"],
        {"quantity": quantity, "stock_qty": new_qty},
    )


def record_stock_movement(
    store: Store,
    actor: str,
    product: dict[str, Any],
    *,
    kind: str,
    quantity: int,
    reason: str,
    on: date,
) -> None:
    """Public stock movement for other domains (catering pre-orders).

    Kind is a product_movements kind ('sale' when stock leaves for a
    pre-order, 'refund' when a cancellation puts it back); the caller
    owns the surrounding transaction and this writes the movement and
    its audit row inside it.
    """
    if kind not in ("sale", "refund"):
        raise ValidationError(f"unsupported external stock movement: {kind!r}")
    _move_stock(
        store,
        actor,
        product,
        kind=kind,
        quantity=quantity,
        unit_cost_cents=None,
        reason=reason,
        on=on,
    )


def receive_stock(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    quantity: int,
    unit_cost_cents: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(quantity, what="quantity", low=1, high=1_000_000)
    if unit_cost_cents is not None:
        require_int_range(
            unit_cost_cents, what="unit cost cents", low=0, high=100_000_000
        )
    on = on or date.today()
    with store.write():
        product = get_product(store, ref)
        if unit_cost_cents is not None:
            # Weighted-average cost so margin reflects what stock cost.
            old_qty = int(product["stock_qty"])
            total_cost = old_qty * int(product["cost_cents"]) + (
                quantity * unit_cost_cents
            )
            average = total_cost // (old_qty + quantity)
            store.execute(
                "UPDATE products SET cost_cents = ? WHERE id = ?",
                (average, product["id"]),
            )
        _move_stock(
            store,
            actor,
            product,
            kind="delivery",
            quantity=quantity,
            unit_cost_cents=unit_cost_cents,
            reason="",
            on=on,
        )
        return _product_view(store, get_product(store, product["id"]))


def adjust_stock(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    delta: int,
    reason: str,
    wastage: bool = False,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if isinstance(delta, bool) or not isinstance(delta, int) or delta == 0:
        raise ValidationError("delta must be a non-zero integer")
    require_int_range(abs(delta), what="delta", low=1, high=1_000_000)
    reason = require_text(reason, what="adjustment reason", max_len=200)
    if wastage and delta > 0:
        raise ValidationError("wastage removes stock; delta must be negative")
    on = on or date.today()
    with store.write():
        product = get_product(store, ref)
        _move_stock(
            store,
            actor,
            product,
            kind="wastage" if wastage else "adjustment",
            quantity=delta,
            unit_cost_cents=None,
            reason=reason,
            on=on,
        )
        return _product_view(store, get_product(store, product["id"]))


def list_products(
    store: Store,
    *,
    station: str | int | None = None,
    category: str | None = None,
    low_stock_only: bool = False,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if category is not None and category not in CATEGORIES:
        raise ValidationError(f"unknown category: {category!r}")
    if status is not None and status not in ("active", "retired"):
        raise ValidationError(f"unknown product status: {status!r}")
    sql = "SELECT * FROM products WHERE 1 = 1"
    params: list[Any] = []
    if station is not None:
        sql += " AND station_id = ?"
        params.append(get_station(store, station)["id"])
    if category is not None:
        sql += " AND category = ?"
        params.append(category)
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if low_stock_only:
        sql += " AND stock_qty <= reorder_level"
    sql += " ORDER BY code"
    return [_product_view(store, r) for r in store.all(sql, tuple(params))]


def get_sale(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(store, "sales", "code", ref, normalize=normalize_code)
    if row is None:
        raise NotFoundError(f"no such sale: {ref!r}")
    return row


def _sale_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    member_code = None
    if row["member_id"] is not None:
        member_code = membership.get_member(store, row["member_id"])["code"]
    return {
        "id": row["id"],
        "code": row["code"],
        "station": get_station(store, row["station_id"])["code"],
        "member": member_code,
        "sold_on": row["sold_on"],
        "payment_method": row["payment_method"],
        "subtotal_cents": row["subtotal_cents"],
        "discount_cents": row["discount_cents"],
        "total_cents": row["total_cents"],
        "total": format_money(row["total_cents"]),
        "status": row["status"],
        "lines": [
            {
                "product": get_product(store, line["product_id"])["code"],
                "quantity": line["quantity"],
                "unit_price_cents": line["unit_price_cents"],
                "amount_cents": line["amount_cents"],
            }
            for line in store.all(
                "SELECT * FROM sale_lines WHERE sale_id = ? ORDER BY id",
                (row["id"],),
            )
        ],
    }


def record_sale(
    store: Store,
    actor: str | None,
    *,
    station: str | int,
    lines: Sequence[tuple[str | int, int]],
    member: str | int | None = None,
    payment_method: str = "card",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if payment_method not in PAYMENT_METHODS:
        raise ValidationError(
            f"payment method must be one of {PAYMENT_METHODS}: {payment_method!r}"
        )
    if not lines:
        raise ValidationError("a sale needs at least one line")
    on = on or date.today()
    with store.write():
        station_row = get_station(store, station)
        # Aggregate repeats of the same product before checking stock.
        wanted: dict[int, int] = {}
        products: dict[int, dict[str, Any]] = {}
        for ref, quantity in lines:
            require_int_range(quantity, what="quantity", low=1, high=100_000)
            product = get_product(store, ref)
            products[product["id"]] = product
            wanted[product["id"]] = wanted.get(product["id"], 0) + quantity
        for product_id, quantity in wanted.items():
            product = products[product_id]
            if product["status"] != "active":
                raise ConflictError(f"product {product['code']} is retired")
            if product["station_id"] != station_row["id"]:
                home = get_station(store, product["station_id"])["code"]
                raise ConflictError(
                    f"product {product['code']} is stocked at {home},"
                    f" not {station_row['code']}"
                )
            if quantity > product["stock_qty"]:
                raise ConflictError(
                    f"product {product['code']} has {product['stock_qty']}"
                    f" in stock, not {quantity}"
                )
        member_id: int | None = None
        discount = 0
        subtotal = sum(
            products[pid]["price_cents"] * qty for pid, qty in wanted.items()
        )
        if member is not None:
            member_view = membership.show_member(store, member, on=on)
            if not member_view["in_date"]:
                raise ConflictError(
                    f"member {member_view['code']} is not in date;"
                    " no member discount"
                )
            member_id = int(member_view["id"])
            discount = subtotal * MEMBER_DISCOUNT_PERCENT // 100
        code = next_code(store, "sales", "SALE")
        sale_id = store.execute(
            "INSERT INTO sales (code, station_id, member_id, sold_on,"
            " payment_method, subtotal_cents, discount_cents, total_cents,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                station_row["id"],
                member_id,
                on.isoformat(),
                payment_method,
                subtotal,
                discount,
                subtotal - discount,
                now_iso(),
            ),
        )
        for product_id, quantity in wanted.items():
            product = products[product_id]
            store.execute(
                "INSERT INTO sale_lines (sale_id, product_id, quantity,"
                " unit_price_cents, unit_cost_cents, amount_cents)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    sale_id,
                    product_id,
                    quantity,
                    product["price_cents"],
                    product["cost_cents"],
                    quantity * product["price_cents"],
                ),
            )
            _move_stock(
                store,
                actor,
                product,
                kind="sale",
                quantity=-quantity,
                unit_cost_cents=None,
                reason=code,
                on=on,
            )
        store.audit(
            actor,
            "sale.record",
            "sale",
            sale_id,
            {"code": code, "total_cents": subtotal - discount},
        )
        return _sale_view(store, get_sale(store, sale_id))


def refund_sale(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        sale = get_sale(store, ref)
        if sale["status"] == "refunded":
            raise ConflictError(f"sale {sale['code']} is already refunded")
        for line in store.all(
            "SELECT * FROM sale_lines WHERE sale_id = ?", (sale["id"],)
        ):
            product = get_product(store, line["product_id"])
            _move_stock(
                store,
                actor,
                product,
                kind="refund",
                quantity=int(line["quantity"]),
                unit_cost_cents=None,
                reason=sale["code"],
                on=on,
            )
        store.execute(
            "UPDATE sales SET status = 'refunded', refunded_on = ? WHERE id = ?",
            (on.isoformat(), sale["id"]),
        )
        store.audit(actor, "sale.refund", "sale", sale["id"], {"code": sale["code"]})
        return _sale_view(store, get_sale(store, sale["id"]))


def list_sales(
    store: Store,
    *,
    station: str | int | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM sales WHERE 1 = 1"
    params: list[Any] = []
    if station is not None:
        sql += " AND station_id = ?"
        params.append(get_station(store, station)["id"])
    if from_date is not None:
        sql += " AND sold_on >= ?"
        params.append(from_date.isoformat())
    if to_date is not None:
        sql += " AND sold_on <= ?"
        params.append(to_date.isoformat())
    sql += " ORDER BY sold_on, code"
    return [_sale_view(store, r) for r in store.all(sql, tuple(params))]


def cash_up(
    store: Store,
    actor: str | None,
    *,
    station: str | int,
    on: date,
    counted_cents: int,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(counted_cents, what="counted cents", low=0, high=100_000_000)
    note = note.strip()
    if len(note) > 200:
        raise ValidationError("note is longer than 200 characters")
    with store.write():
        station_row = get_station(store, station)
        existing = store.one(
            "SELECT id FROM cash_ups WHERE station_id = ? AND on_date = ?",
            (station_row["id"], on.isoformat()),
        )
        if existing is not None:
            raise ConflictError(
                f"{station_row['code']} was already cashed up for" f" {on.isoformat()}"
            )
        expected_row = store.one(
            "SELECT COALESCE(SUM(total_cents), 0) AS cents FROM sales"
            " WHERE station_id = ? AND sold_on = ?"
            " AND payment_method = 'cash' AND status = 'completed'",
            (station_row["id"], on.isoformat()),
        )
        expected = int(expected_row["cents"]) if expected_row else 0
        variance = counted_cents - expected
        cash_up_id = store.execute(
            "INSERT INTO cash_ups (station_id, on_date, expected_cash_cents,"
            " counted_cents, variance_cents, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                station_row["id"],
                on.isoformat(),
                expected,
                counted_cents,
                variance,
                note,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "retail.cash_up",
            "cash_up",
            cash_up_id,
            {"station": station_row["code"], "variance_cents": variance},
        )
        return {
            "id": cash_up_id,
            "station": station_row["code"],
            "on_date": on.isoformat(),
            "expected_cash_cents": expected,
            "expected_cash": format_money(expected),
            "counted_cents": counted_cents,
            "variance_cents": variance,
            "variance": format_money(variance),
            "note": note,
        }


def retail_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    sales = store.one(
        "SELECT COALESCE(SUM(total_cents), 0) AS cents,"
        " COALESCE(SUM(discount_cents), 0) AS discount, COUNT(*) AS n"
        " FROM sales WHERE sold_on BETWEEN ? AND ? AND status = 'completed'",
        (from_date.isoformat(), to_date.isoformat()),
    )
    refunds = store.one(
        "SELECT COUNT(*) AS n FROM sales"
        " WHERE sold_on BETWEEN ? AND ? AND status = 'refunded'",
        (from_date.isoformat(), to_date.isoformat()),
    )
    margin = store.one(
        "SELECT COALESCE(SUM(l.amount_cents"
        " - l.quantity * l.unit_cost_cents), 0) AS cents"
        " FROM sale_lines l JOIN sales s ON s.id = l.sale_id"
        " WHERE s.sold_on BETWEEN ? AND ? AND s.status = 'completed'",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_category = [
        {
            "category": row["category"],
            "amount_cents": int(row["cents"]),
            "quantity": int(row["qty"]),
        }
        for row in store.all(
            "SELECT p.category AS category, SUM(l.amount_cents) AS cents,"
            " SUM(l.quantity) AS qty FROM sale_lines l"
            " JOIN sales s ON s.id = l.sale_id"
            " JOIN products p ON p.id = l.product_id"
            " WHERE s.sold_on BETWEEN ? AND ? AND s.status = 'completed'"
            " GROUP BY p.category ORDER BY p.category",
            (from_date.isoformat(), to_date.isoformat()),
        )
    ]
    wastage = store.one(
        "SELECT COALESCE(SUM(-m.quantity * p.cost_cents), 0) AS cents"
        " FROM product_movements m JOIN products p ON p.id = m.product_id"
        " WHERE m.kind = 'wastage' AND m.on_date BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    variance = store.one(
        "SELECT COALESCE(SUM(variance_cents), 0) AS cents, COUNT(*) AS n"
        " FROM cash_ups WHERE on_date BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    total = int(sales["cents"]) if sales else 0
    margin_cents = int(margin["cents"]) if margin else 0
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "sales": int(sales["n"]) if sales else 0,
        "refunded_sales": int(refunds["n"]) if refunds else 0,
        "takings_cents": total,
        "takings": format_money(total),
        "discounts_cents": int(sales["discount"]) if sales else 0,
        "gross_margin_cents": margin_cents,
        "gross_margin": format_money(margin_cents),
        "by_category": by_category,
        "wastage_cents": int(wastage["cents"]) if wastage else 0,
        "cash_ups": int(variance["n"]) if variance else 0,
        "cash_variance_cents": int(variance["cents"]) if variance else 0,
        "low_stock": len(list_products(store, low_stock_only=True, status="active")),
    }
