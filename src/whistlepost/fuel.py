"""Coal, diesel and water: station stocks and locomotive consumption.

Steam locomotives burn coal and drink water; diesels burn diesel.
Stocks live at stations that actually have the facility (a coal stage
or a water column; a diesel tank can go anywhere open), are capped by
a physical capacity, and carry a weighted-average unit cost so issues
to a locomotive are costed at what the pile really cost. An issue may
name the service it fuelled, in which case the service's formation
must be hauled by that locomotive and the date must match — that is
what makes per-service and per-locomotive consumption trustworthy
rather than a pile of unattributed withdrawals.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import require_actor
from .stock import get_locomotive
from .store import Store, now_iso
from .trains import get_service
from .values import format_money, require_int_range, require_text

COMMODITIES = ("coal", "diesel", "water")
UNITS = {"coal": "kg", "diesel": "litres", "water": "litres"}
# What each kind of locomotive may be issued.
LOCO_COMMODITIES: dict[str, tuple[str, ...]] = {
    "steam": ("coal", "water"),
    "diesel": ("diesel",),
}
MAX_QUANTITY = 10_000_000


def _check_commodity(commodity: str) -> str:
    if commodity not in COMMODITIES:
        raise ValidationError(f"commodity must be one of {COMMODITIES}: {commodity!r}")
    return commodity


def _facility_problem(station: dict[str, Any], commodity: str) -> str | None:
    if station["status"] == "closed":
        return f"station {station['code']} is closed"
    if commodity == "coal" and not station["has_coal"]:
        return f"station {station['code']} has no coal stage"
    if commodity == "water" and not station["has_water"]:
        return f"station {station['code']} has no water column"
    return None


def _stock_row(store: Store, station_id: int, commodity: str) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM fuel_stocks WHERE station_id = ? AND commodity = ?",
        (station_id, commodity),
    )


def _require_stock(
    store: Store, station: dict[str, Any], commodity: str
) -> dict[str, Any]:
    row = _stock_row(store, station["id"], commodity)
    if row is None:
        raise NotFoundError(
            f"no {commodity} stock configured at {station['code']}"
            " (run 'fuel configure' first)"
        )
    return row


def _stock_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    station = get_station(store, row["station_id"])
    return {
        "id": row["id"],
        "station": station["code"],
        "commodity": row["commodity"],
        "unit": UNITS[row["commodity"]],
        "quantity": row["quantity"],
        "capacity": row["capacity"],
        "reorder_level": row["reorder_level"],
        "low": row["quantity"] <= row["reorder_level"],
        "avg_unit_cost_cents": row["avg_unit_cost_cents"],
        "value_cents": row["quantity"] * row["avg_unit_cost_cents"],
        "value": format_money(row["quantity"] * row["avg_unit_cost_cents"]),
    }


def configure_stock(
    store: Store,
    actor: str | None,
    *,
    station: str | int,
    commodity: str,
    capacity: int,
    reorder_level: int = 0,
    opening_quantity: int = 0,
    unit_cost_cents: int = 0,
) -> dict[str, Any]:
    """Create a station stock, or resize one that already exists."""
    actor = require_actor(actor)
    commodity = _check_commodity(commodity)
    require_int_range(capacity, what="capacity", low=1, high=MAX_QUANTITY)
    require_int_range(reorder_level, what="reorder level", low=0, high=MAX_QUANTITY)
    require_int_range(
        opening_quantity, what="opening quantity", low=0, high=MAX_QUANTITY
    )
    require_int_range(unit_cost_cents, what="unit cost cents", low=0, high=1_000_000)
    if reorder_level >= capacity:
        raise ValidationError("reorder level must be below capacity")
    if opening_quantity > capacity:
        raise ValidationError("opening quantity exceeds capacity")
    with store.write():
        station_row = get_station(store, station)
        problem = _facility_problem(station_row, commodity)
        if problem:
            raise ConflictError(problem)
        existing = _stock_row(store, station_row["id"], commodity)
        if existing is not None:
            if opening_quantity:
                raise ConflictError(
                    f"{commodity} stock at {station_row['code']} already exists;"
                    " record a delivery or adjustment instead"
                )
            if capacity < existing["quantity"]:
                raise ConflictError(
                    f"capacity {capacity} is below the {existing['quantity']}"
                    f" {UNITS[commodity]} already in stock"
                )
            store.execute(
                "UPDATE fuel_stocks SET capacity = ?, reorder_level = ?"
                " WHERE id = ?",
                (capacity, reorder_level, existing["id"]),
            )
            stock_id = existing["id"]
        else:
            stock_id = store.execute(
                "INSERT INTO fuel_stocks (station_id, commodity, quantity,"
                " capacity, reorder_level, avg_unit_cost_cents, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    station_row["id"],
                    commodity,
                    opening_quantity,
                    capacity,
                    reorder_level,
                    unit_cost_cents,
                    now_iso(),
                ),
            )
        store.audit(
            actor,
            "fuel.configure",
            "fuel_stock",
            stock_id,
            {"station": station_row["code"], "commodity": commodity},
        )
        row = _stock_row(store, station_row["id"], commodity)
        if row is None:  # pragma: no cover - just written
            raise NotFoundError("fuel stock vanished")
        return _stock_view(store, row)


def _movement_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    station = get_station(store, row["station_id"])
    loco = (
        get_locomotive(store, row["locomotive_id"])["number"]
        if row["locomotive_id"] is not None
        else None
    )
    return {
        "id": row["id"],
        "station": station["code"],
        "commodity": row["commodity"],
        "unit": UNITS[row["commodity"]],
        "kind": row["kind"],
        "quantity": row["quantity"],
        "locomotive": loco,
        "service_id": row["service_id"],
        "unit_cost_cents": row["unit_cost_cents"],
        "total_cents": row["total_cents"],
        "total": format_money(row["total_cents"]),
        "on_date": row["on_date"],
        "note": row["note"],
    }


def _record(
    store: Store,
    actor: str,
    *,
    station: dict[str, Any],
    stock: dict[str, Any],
    kind: str,
    quantity: int,
    locomotive_id: int | None,
    service_id: int | None,
    unit_cost_cents: int,
    on: date,
    note: str,
) -> dict[str, Any]:
    movement_id = store.execute(
        "INSERT INTO fuel_movements (station_id, commodity, kind, quantity,"
        " locomotive_id, service_id, unit_cost_cents, total_cents, on_date,"
        " note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            station["id"],
            stock["commodity"],
            kind,
            quantity,
            locomotive_id,
            service_id,
            unit_cost_cents,
            abs(quantity) * unit_cost_cents,
            on.isoformat(),
            note,
            now_iso(),
        ),
    )
    store.audit(
        actor,
        f"fuel.{kind}",
        "fuel_movement",
        movement_id,
        {
            "station": station["code"],
            "commodity": stock["commodity"],
            "quantity": quantity,
        },
    )
    row = store.one("SELECT * FROM fuel_movements WHERE id = ?", (movement_id,))
    if row is None:  # pragma: no cover - just written
        raise NotFoundError("fuel movement vanished")
    return _movement_view(store, row)


def record_delivery(
    store: Store,
    actor: str | None,
    *,
    station: str | int,
    commodity: str,
    quantity: int,
    unit_cost_cents: int = 0,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    commodity = _check_commodity(commodity)
    require_int_range(quantity, what="quantity", low=1, high=MAX_QUANTITY)
    require_int_range(unit_cost_cents, what="unit cost cents", low=0, high=1_000_000)
    on = on or date.today()
    with store.write():
        station_row = get_station(store, station)
        stock = _require_stock(store, station_row, commodity)
        new_quantity = stock["quantity"] + quantity
        if new_quantity > stock["capacity"]:
            raise ConflictError(
                f"delivery of {quantity} {UNITS[commodity]} overflows the"
                f" {commodity} stock at {station_row['code']}"
                f" ({stock['quantity']}/{stock['capacity']})"
            )
        # Weighted-average cost of the pile after this delivery.
        total_value = (
            stock["quantity"] * stock["avg_unit_cost_cents"]
            + quantity * unit_cost_cents
        )
        avg = total_value // new_quantity if new_quantity else unit_cost_cents
        store.execute(
            "UPDATE fuel_stocks SET quantity = ?, avg_unit_cost_cents = ?"
            " WHERE id = ?",
            (new_quantity, avg, stock["id"]),
        )
        return _record(
            store,
            actor,
            station=station_row,
            stock=stock,
            kind="delivery",
            quantity=quantity,
            locomotive_id=None,
            service_id=None,
            unit_cost_cents=unit_cost_cents,
            on=on,
            note=note.strip()[:200],
        )


def record_issue(
    store: Store,
    actor: str | None,
    *,
    station: str | int,
    commodity: str,
    quantity: int,
    locomotive: str | int,
    service: str | int | None = None,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    commodity = _check_commodity(commodity)
    require_int_range(quantity, what="quantity", low=1, high=MAX_QUANTITY)
    on = on or date.today()
    with store.write():
        station_row = get_station(store, station)
        loco = get_locomotive(store, locomotive)
        if commodity not in LOCO_COMMODITIES[loco["kind"]]:
            raise ValidationError(
                f"a {loco['kind']} locomotive does not take {commodity}"
                f" (takes {', '.join(LOCO_COMMODITIES[loco['kind']])})"
            )
        if loco["status"] == "withdrawn":
            raise ConflictError(f"locomotive {loco['number']} is withdrawn")
        stock = _require_stock(store, station_row, commodity)
        service_id: int | None = None
        if service is not None:
            svc = get_service(store, service, on=on)
            if svc["status"] == "cancelled":
                raise ConflictError(f"service {svc['code']} is cancelled")
            formation = store.one(
                "SELECT * FROM formations WHERE id = ?", (svc["formation_id"],)
            )
            if formation is None or formation["locomotive_id"] != loco["id"]:
                raise ValidationError(
                    f"service {svc['code']} is not hauled by {loco['number']}"
                )
            service_id = svc["id"]
        if quantity > stock["quantity"]:
            raise ConflictError(
                f"only {stock['quantity']} {UNITS[commodity]} of {commodity}"
                f" at {station_row['code']}, cannot issue {quantity}"
            )
        store.execute(
            "UPDATE fuel_stocks SET quantity = quantity - ? WHERE id = ?",
            (quantity, stock["id"]),
        )
        return _record(
            store,
            actor,
            station=station_row,
            stock=stock,
            kind="issue",
            quantity=-quantity,
            locomotive_id=loco["id"],
            service_id=service_id,
            unit_cost_cents=stock["avg_unit_cost_cents"],
            on=on,
            note=note.strip()[:200],
        )


def record_adjustment(
    store: Store,
    actor: str | None,
    *,
    station: str | int,
    commodity: str,
    delta: int,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Stocktake correction: signed, reasoned, never out of bounds."""
    actor = require_actor(actor)
    commodity = _check_commodity(commodity)
    if isinstance(delta, bool) or not isinstance(delta, int) or delta == 0:
        raise ValidationError("adjustment delta must be a non-zero integer")
    require_int_range(abs(delta), what="delta", low=1, high=MAX_QUANTITY)
    reason = require_text(reason, what="adjustment reason", max_len=200)
    on = on or date.today()
    with store.write():
        station_row = get_station(store, station)
        stock = _require_stock(store, station_row, commodity)
        new_quantity = stock["quantity"] + delta
        if not 0 <= new_quantity <= stock["capacity"]:
            raise ConflictError(
                f"adjustment would take {commodity} at {station_row['code']}"
                f" to {new_quantity}, outside 0..{stock['capacity']}"
            )
        store.execute(
            "UPDATE fuel_stocks SET quantity = ? WHERE id = ?",
            (new_quantity, stock["id"]),
        )
        return _record(
            store,
            actor,
            station=station_row,
            stock=stock,
            kind="adjustment",
            quantity=delta,
            locomotive_id=None,
            service_id=None,
            unit_cost_cents=stock["avg_unit_cost_cents"],
            on=on,
            note=reason,
        )


def list_stocks(
    store: Store, *, low_only: bool = False, commodity: str | None = None
) -> list[dict[str, Any]]:
    if commodity is not None:
        _check_commodity(commodity)
    sql = "SELECT * FROM fuel_stocks WHERE 1 = 1"
    params: list[Any] = []
    if commodity is not None:
        sql += " AND commodity = ?"
        params.append(commodity)
    if low_only:
        sql += " AND quantity <= reorder_level"
    sql += " ORDER BY station_id, commodity"
    return [_stock_view(store, r) for r in store.all(sql, tuple(params))]


def list_movements(
    store: Store,
    *,
    commodity: str | None = None,
    locomotive: str | int | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    if commodity is not None:
        _check_commodity(commodity)
    require_int_range(limit, what="limit", low=1, high=1000)
    sql = "SELECT * FROM fuel_movements WHERE 1 = 1"
    params: list[Any] = []
    if commodity is not None:
        sql += " AND commodity = ?"
        params.append(commodity)
    if locomotive is not None:
        sql += " AND locomotive_id = ?"
        params.append(get_locomotive(store, locomotive)["id"])
    sql += " ORDER BY on_date DESC, id DESC LIMIT ?"
    params.append(limit)
    return [_movement_view(store, r) for r in store.all(sql, tuple(params))]


def fuel_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT commodity, kind, SUM(quantity) AS qty,"
        " SUM(total_cents) AS cents, COUNT(*) AS n FROM fuel_movements"
        " WHERE on_date BETWEEN ? AND ? GROUP BY commodity, kind",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_commodity: dict[str, dict[str, int]] = {
        c: {"delivered": 0, "issued": 0, "delivery_cents": 0, "issue_cents": 0}
        for c in COMMODITIES
    }
    for row in rows:
        bucket = by_commodity[row["commodity"]]
        if row["kind"] == "delivery":
            bucket["delivered"] += int(row["qty"])
            bucket["delivery_cents"] += int(row["cents"])
        elif row["kind"] == "issue":
            bucket["issued"] += -int(row["qty"])
            bucket["issue_cents"] += int(row["cents"])
    loco_rows = store.all(
        "SELECT locomotive_id, commodity, SUM(-quantity) AS qty,"
        " SUM(total_cents) AS cents FROM fuel_movements"
        " WHERE kind = 'issue' AND on_date BETWEEN ? AND ?"
        " GROUP BY locomotive_id, commodity ORDER BY cents DESC",
        (from_date.isoformat(), to_date.isoformat()),
    )
    consumption = [
        {
            "locomotive": get_locomotive(store, r["locomotive_id"])["number"],
            "commodity": r["commodity"],
            "unit": UNITS[r["commodity"]],
            "quantity": int(r["qty"]),
            "cost_cents": int(r["cents"]),
            "cost": format_money(int(r["cents"])),
        }
        for r in loco_rows
    ]
    stocks = list_stocks(store)
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "by_commodity": [
            {"commodity": c, "unit": UNITS[c], **by_commodity[c]} for c in COMMODITIES
        ],
        "consumption": consumption,
        "low_stocks": [s for s in stocks if s["low"]],
        "stock_value_cents": sum(s["value_cents"] for s in stocks),
        "stock_value": format_money(sum(s["value_cents"] for s in stocks)),
    }
