"""Station tenancies: the cafe, the shop and the workshop arch.

The railway lets its station buildings -- a cafe at the terminus, a
model shop, a workshop arch -- to tenants who pay monthly rent in
advance against a deposit.  A unit cannot be promised twice: live
tenancies on the same unit may not overlap.  The deposit must be
paid exactly before the keys change hands, and rent is charged
period by period through the once-only invoice wiring, pro-rata
for a part month at either end of the term, so re-running the
rent run cannot double-bill a month.

A rent review lifts the rent for periods not yet invoiced; periods
already billed keep the rent they were billed at.  Ending a
tenancy settles the deposit against arrears and dilapidations --
what is left goes back to the tenant, and if the damage outruns
the deposit the balance is invoiced.  Terminating early inside a
break clause still owes rent to the break date.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Any

from .billing import find_charge_invoice, get_customer, issue_charge_invoice, next_code
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import format_money, normalize_code, require_int_range, require_text

UNIT_KINDS = ("cafe", "shop", "workshop", "office", "storage", "other")
UNIT_STATUSES = ("available", "closed")
TENANCY_STATUSES = ("reserved", "active", "ended", "terminated")
PAYMENT_METHODS = ("card", "cash", "bank", "cheque")
RENT_DUE_DAYS = 14


def get_unit(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "station_units", "code", ref, normalize=normalize_code
    )
    if row is None:
        raise NotFoundError(f"no such station unit: {ref!r}")
    return row


def get_tenancy(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "tenancies", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such tenancy: {ref!r}")
    return row


def _add_months(day: date, months: int) -> date:
    month = day.month - 1 + months
    year = day.year + month // 12
    month = month % 12 + 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def _periods(starts: date, ends: date) -> list[tuple[date, date]]:
    """Monthly rent periods, the last clipped to the term end."""
    periods: list[tuple[date, date]] = []
    cursor = starts
    while cursor <= ends:
        period_end = min(_add_months(cursor, 1) - timedelta(days=1), ends)
        periods.append((cursor, period_end))
        cursor = period_end + timedelta(days=1)
    return periods


def _period_amount(
    monthly_cents: int, period_start: date, period_end: date, anchor: date
) -> int:
    full_end = _add_months(period_start, 1) - timedelta(days=1)
    if period_end >= full_end:
        return monthly_cents
    days = (period_end - period_start).days + 1
    month_days = (full_end - period_start).days + 1
    return monthly_cents * days // month_days


def _arrears_cents(store: Store, tenancy_id: int, on: date) -> int:
    """Invoiced rent past its due date and still unpaid."""
    rows = store.all(
        "SELECT p.id AS period_id, p.amount_cents, i.id AS invoice_id,"
        " i.due_on FROM tenancy_rent_periods p"
        " JOIN invoice_lines l ON l.source_type = 'tenancy_rent'"
        " AND l.source_id = p.id"
        " JOIN invoices i ON i.id = l.invoice_id"
        " WHERE p.tenancy_id = ? AND i.status IN ('issued', 'part_paid')"
        " AND i.due_on < ?",
        (tenancy_id, on.isoformat()),
    )
    arrears = 0
    for row in rows:
        paid = store.one(
            "SELECT COALESCE(SUM(amount_cents), 0) AS total"
            " FROM invoice_payments WHERE invoice_id = ?",
            (row["invoice_id"],),
        )
        arrears += int(row["amount_cents"]) - int(paid["total"] if paid else 0)
    return max(arrears, 0)


def _unit_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    station = get_station(store, int(row["station_id"]))
    live = store.one(
        "SELECT code FROM tenancies WHERE unit_id = ?"
        " AND status IN ('reserved', 'active')"
        " AND starts_on <= ? AND ends_on >= ? ORDER BY starts_on",
        (row["id"], on.isoformat(), on.isoformat()),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "station": station["code"],
        "name": row["name"],
        "kind": row["kind"],
        "area_sqm": row["area_sqm"],
        "status": row["status"],
        "occupied_by": live["code"] if live is not None else None,
        "notes": row["notes"] or None,
    }


def _tenancy_view(
    store: Store, row: dict[str, Any], on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    unit = get_unit(store, int(row["unit_id"]))
    tenant = get_customer(store, int(row["tenant_id"]))
    periods = store.all(
        "SELECT * FROM tenancy_rent_periods WHERE tenancy_id = ?"
        " ORDER BY period_start",
        (row["id"],),
    )
    invoiced = 0
    for period in periods:
        if find_charge_invoice(store, "tenancy_rent", int(period["id"])) is not None:
            invoiced += int(period["amount_cents"])
    return {
        "id": row["id"],
        "code": row["code"],
        "unit": unit["code"],
        "station": get_station(store, int(unit["station_id"]))["code"],
        "tenant": tenant["code"],
        "tenant_name": tenant["name"],
        "status": row["status"],
        "starts_on": row["starts_on"],
        "ends_on": row["ends_on"],
        "monthly_rent_cents": row["monthly_rent_cents"],
        "monthly_rent": format_money(int(row["monthly_rent_cents"])),
        "deposit_cents": row["deposit_cents"],
        "deposit_paid_on": row["deposit_paid_on"],
        "break_on": row["break_on"],
        "rent_periods": len(periods),
        "rent_invoiced_cents": invoiced,
        "arrears_cents": _arrears_cents(store, int(row["id"]), on),
        "ended_on": row["ended_on"],
        "end_reason": row["end_reason"] or None,
        "dilapidations_cents": row["dilapidations_cents"],
        "deposit_refund_cents": row["deposit_refund_cents"],
        "notes": row["notes"] or None,
    }


def add_unit(
    store: Store,
    actor: str | None,
    *,
    code: str,
    station_ref: str | int,
    name: str,
    kind: str,
    area_sqm: int,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="unit code")
    name = require_text(name, what="unit name", max_len=120)
    if kind not in UNIT_KINDS:
        raise ValidationError(f"kind must be one of {', '.join(UNIT_KINDS)}")
    require_int_range(area_sqm, what="area sqm", low=1, high=100_000)
    with store.write():
        station = get_station(store, station_ref)
        if store.one("SELECT id FROM station_units WHERE code = ?", (code,)):
            raise ConflictError(f"unit code {code} already exists")
        unit_id = store.execute(
            "INSERT INTO station_units (code, station_id, name, kind,"
            " area_sqm, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (code, station["id"], name, kind, area_sqm, notes.strip(), now_iso()),
        )
        store.audit(actor, "tenancy.unit_add", "station_unit", unit_id, {"code": code})
        return _unit_view(store, get_unit(store, unit_id), date.today())


def set_unit_status(
    store: Store, actor: str | None, ref: str | int, *, status: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    if status not in UNIT_STATUSES:
        raise ValidationError(f"status must be one of {', '.join(UNIT_STATUSES)}")
    with store.write():
        row = get_unit(store, ref)
        if status == "closed":
            live = store.one(
                "SELECT code FROM tenancies WHERE unit_id = ?"
                " AND status IN ('reserved', 'active')",
                (row["id"],),
            )
            if live is not None:
                raise ConflictError(
                    f"unit {row['code']} is let under {live['code']};"
                    " it cannot close around its tenant"
                )
        store.execute(
            "UPDATE station_units SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "tenancy.unit_status",
            "station_unit",
            int(row["id"]),
            {"code": row["code"], "status": status},
        )
        return _unit_view(store, get_unit(store, int(row["id"])), date.today())


def list_units(
    store: Store, *, station_ref: str | int | None = None, on: date | None = None
) -> list[dict[str, Any]]:
    on = on or date.today()
    rows = store.all("SELECT * FROM station_units ORDER BY code")
    if station_ref is not None:
        station = get_station(store, station_ref)
        rows = [r for r in rows if int(r["station_id"]) == int(station["id"])]
    return [_unit_view(store, r, on) for r in rows]


def reserve_tenancy(
    store: Store,
    actor: str | None,
    *,
    unit_ref: str | int,
    tenant_ref: str | int,
    starts_on: date,
    ends_on: date,
    monthly_rent_cents: int,
    deposit_cents: int = 0,
    break_on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if ends_on < starts_on:
        raise ValidationError("the tenancy ends before it starts")
    require_int_range(
        monthly_rent_cents, what="monthly rent cents", low=1, high=100_000_000
    )
    require_int_range(deposit_cents, what="deposit cents", low=0, high=100_000_000)
    if break_on is not None and not starts_on < break_on < ends_on:
        raise ValidationError("the break date must fall inside the term")
    with store.write():
        unit = get_unit(store, unit_ref)
        tenant = get_customer(store, tenant_ref)
        if unit["status"] != "available":
            raise ConflictError(f"unit {unit['code']} is {unit['status']}")
        if tenant["status"] != "active":
            raise ConflictError(
                f"tenant {tenant['code']} is {tenant['status']};"
                " units are let to active tenants"
            )
        clash = store.one(
            "SELECT code, starts_on, ends_on FROM tenancies"
            " WHERE unit_id = ? AND status IN ('reserved', 'active')"
            " AND starts_on <= ? AND ends_on >= ?",
            (unit["id"], ends_on.isoformat(), starts_on.isoformat()),
        )
        if clash is not None:
            raise ConflictError(
                f"unit {unit['code']} is already let under"
                f" {clash['code']} ({clash['starts_on']} to"
                f" {clash['ends_on']})"
            )
        code = next_code(store, "tenancies", "TEN")
        tenancy_id = store.execute(
            "INSERT INTO tenancies (code, unit_id, tenant_id,"
            " starts_on, ends_on, monthly_rent_cents, deposit_cents,"
            " break_on, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                unit["id"],
                tenant["id"],
                starts_on.isoformat(),
                ends_on.isoformat(),
                monthly_rent_cents,
                deposit_cents,
                break_on.isoformat() if break_on else None,
                notes.strip(),
                now_iso(),
            ),
        )
        for period_start, period_end in _periods(starts_on, ends_on):
            store.execute(
                "INSERT INTO tenancy_rent_periods (tenancy_id,"
                " period_start, period_end, amount_cents, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    tenancy_id,
                    period_start.isoformat(),
                    period_end.isoformat(),
                    _period_amount(
                        monthly_rent_cents, period_start, period_end, starts_on
                    ),
                    now_iso(),
                ),
            )
        store.audit(
            actor,
            "tenancy.reserve",
            "tenancy",
            tenancy_id,
            {"code": code, "unit": unit["code"], "tenant": tenant["code"]},
        )
        return _tenancy_view(store, get_tenancy(store, tenancy_id))


def activate_tenancy(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    deposit_paid_cents: int,
    method: str = "bank",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if method not in PAYMENT_METHODS:
        raise ValidationError(f"method must be one of {', '.join(PAYMENT_METHODS)}")
    with store.write():
        row = get_tenancy(store, ref)
        if row["status"] != "reserved":
            raise ConflictError(
                f"tenancy {row['code']} is {row['status']};"
                " only a reserved tenancy takes the keys"
            )
        if deposit_paid_cents != int(row["deposit_cents"]):
            raise ConflictError(
                f"deposit is {format_money(int(row['deposit_cents']))};"
                f" {format_money(deposit_paid_cents)} does not hand"
                " over the keys -- the deposit is paid exactly"
            )
        store.execute(
            "UPDATE tenancies SET status = 'active',"
            " deposit_paid_on = ?, deposit_method = ? WHERE id = ?",
            (on.isoformat(), method, row["id"]),
        )
        store.audit(
            actor,
            "tenancy.activate",
            "tenancy",
            int(row["id"]),
            {"code": row["code"], "deposit_cents": deposit_paid_cents},
        )
        return _tenancy_view(store, get_tenancy(store, int(row["id"])), on)


def charge_rent(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Invoice every rent period that has started and is unbilled."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_tenancy(store, ref)
        if row["status"] not in ("active", "ended", "terminated"):
            raise ConflictError(
                f"tenancy {row['code']} is {row['status']};"
                " rent is charged on a live or settled tenancy"
            )
        unit = get_unit(store, int(row["unit_id"]))
        periods = store.all(
            "SELECT * FROM tenancy_rent_periods WHERE tenancy_id = ?"
            " AND period_start <= ? ORDER BY period_start",
            (row["id"], on.isoformat()),
        )
        invoiced: list[dict[str, Any]] = []
        for period in periods:
            if (
                find_charge_invoice(store, "tenancy_rent", int(period["id"]))
                is not None
            ):
                continue
            invoice = issue_charge_invoice(
                store,
                actor,
                customer_id=int(row["tenant_id"]),
                source_type="tenancy_rent",
                source_id=int(period["id"]),
                description=(
                    f"Rent {row['code']} {unit['code']}"
                    f" {period['period_start']} to {period['period_end']}"
                ),
                amount_cents=int(period["amount_cents"]),
                on=on,
                due_on=on + timedelta(days=RENT_DUE_DAYS),
            )
            invoiced.append(
                {
                    "period_start": period["period_start"],
                    "period_end": period["period_end"],
                    "amount_cents": period["amount_cents"],
                    "invoice": invoice["code"],
                }
            )
        store.audit(
            actor,
            "tenancy.charge_rent",
            "tenancy",
            int(row["id"]),
            {"code": row["code"], "periods": len(invoiced)},
        )
        view = _tenancy_view(store, get_tenancy(store, int(row["id"])), on)
        view["invoiced_now"] = invoiced
        return view


def review_rent(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    new_monthly_cents: int,
    from_on: date,
) -> dict[str, Any]:
    """Lift the rent for unbilled periods starting on/after a date."""
    actor = require_actor(actor)
    require_int_range(
        new_monthly_cents, what="new monthly rent cents", low=1, high=100_000_000
    )
    with store.write():
        row = get_tenancy(store, ref)
        if row["status"] not in ("reserved", "active"):
            raise ConflictError(
                f"tenancy {row['code']} is {row['status']};"
                " its rent is no longer reviewed"
            )
        periods = store.all(
            "SELECT * FROM tenancy_rent_periods WHERE tenancy_id = ?"
            " AND period_start >= ? ORDER BY period_start",
            (row["id"], from_on.isoformat()),
        )
        changed = 0
        for period in periods:
            if (
                find_charge_invoice(store, "tenancy_rent", int(period["id"]))
                is not None
            ):
                continue
            amount = _period_amount(
                new_monthly_cents,
                date.fromisoformat(str(period["period_start"])),
                date.fromisoformat(str(period["period_end"])),
                date.fromisoformat(str(row["starts_on"])),
            )
            store.execute(
                "UPDATE tenancy_rent_periods SET amount_cents = ?" " WHERE id = ?",
                (amount, period["id"]),
            )
            changed += 1
        store.execute(
            "UPDATE tenancies SET monthly_rent_cents = ? WHERE id = ?",
            (new_monthly_cents, row["id"]),
        )
        store.audit(
            actor,
            "tenancy.review_rent",
            "tenancy",
            int(row["id"]),
            {
                "code": row["code"],
                "new_monthly_cents": new_monthly_cents,
                "periods_changed": changed,
            },
        )
        view = _tenancy_view(store, get_tenancy(store, int(row["id"])))
        view["periods_changed"] = changed
        return view


def end_tenancy(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    dilapidations_cents: int = 0,
    on: date | None = None,
    early: bool = False,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="end reason")
    on = on or date.today()
    require_int_range(
        dilapidations_cents, what="dilapidations cents", low=0, high=100_000_000
    )
    with store.write():
        row = get_tenancy(store, ref)
        if row["status"] not in ("reserved", "active"):
            raise ConflictError(
                f"tenancy {row['code']} is {row['status']}; it has already ended"
            )
        if early and row["status"] == "active":
            break_on = row["break_on"]
            if break_on is None:
                raise ConflictError(
                    f"tenancy {row['code']} has no break clause;"
                    f" it runs to {row['ends_on']}"
                )
            if on.isoformat() < str(break_on):
                raise ConflictError(
                    f"the break date is {break_on}; rent is owed"
                    " to then however early the keys come back"
                )
        # Bill any rent that has started before settling up.
        if row["status"] == "active":
            charge_rent(store, actor, int(row["id"]), on=on)
        arrears = _arrears_cents(store, int(row["id"]), on + timedelta(days=3650))
        deposit = int(row["deposit_cents"]) if row["status"] == "active" else 0
        refund = deposit - arrears - dilapidations_cents
        balance_due = 0
        if refund < 0:
            balance_due = -refund
            refund = 0
        status = "terminated" if early else "ended"
        store.execute(
            "UPDATE tenancies SET status = ?, ended_on = ?,"
            " end_reason = ?, dilapidations_cents = ?,"
            " deposit_refund_cents = ? WHERE id = ?",
            (status, on.isoformat(), reason, dilapidations_cents, refund, row["id"]),
        )
        if balance_due > 0:
            unit = get_unit(store, int(row["unit_id"]))
            issue_charge_invoice(
                store,
                actor,
                customer_id=int(row["tenant_id"]),
                source_type="tenancy_dilapidations",
                source_id=int(row["id"]),
                description=(
                    f"Tenancy {row['code']} {unit['code']} settlement:"
                    f" arrears and dilapidations beyond the deposit"
                ),
                amount_cents=balance_due,
                on=on,
                due_on=on + timedelta(days=RENT_DUE_DAYS),
            )
        store.audit(
            actor,
            "tenancy.end",
            "tenancy",
            int(row["id"]),
            {
                "code": row["code"],
                "status": status,
                "arrears_cents": arrears,
                "refund_cents": refund,
                "balance_due_cents": balance_due,
            },
        )
        view = _tenancy_view(store, get_tenancy(store, int(row["id"])), on)
        view["balance_due_cents"] = balance_due
        return view


def list_tenancies(
    store: Store,
    *,
    status: str | None = None,
    unit_ref: str | int | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in TENANCY_STATUSES:
        raise ValidationError(f"status must be one of {', '.join(TENANCY_STATUSES)}")
    rows = store.all("SELECT * FROM tenancies ORDER BY starts_on, id")
    if unit_ref is not None:
        unit = get_unit(store, unit_ref)
        rows = [r for r in rows if int(r["unit_id"]) == int(unit["id"])]
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    return [_tenancy_view(store, r, on) for r in rows]


def show_tenancy(
    store: Store, ref: str | int, on: date | None = None
) -> dict[str, Any]:
    row = get_tenancy(store, ref)
    view = _tenancy_view(store, row, on)
    periods = store.all(
        "SELECT * FROM tenancy_rent_periods WHERE tenancy_id = ?"
        " ORDER BY period_start",
        (row["id"],),
    )
    view["period_list"] = [
        {
            "period_start": p["period_start"],
            "period_end": p["period_end"],
            "amount_cents": p["amount_cents"],
            "invoice": (
                inv["code"]
                if (inv := find_charge_invoice(store, "tenancy_rent", int(p["id"])))
                is not None
                else None
            ),
        }
        for p in periods
    ]
    return view


def tenancies_due(
    store: Store, *, on: date | None = None, within_days: int = 90
) -> dict[str, Any]:
    on = on or date.today()
    require_int_range(within_days, what="within days", low=0, high=730)
    horizon = (on + timedelta(days=within_days)).isoformat()
    expiring = [
        _tenancy_view(store, r, on)
        for r in store.all(
            "SELECT * FROM tenancies WHERE status = 'active'"
            " AND ends_on BETWEEN ? AND ? ORDER BY ends_on",
            (on.isoformat(), horizon),
        )
    ]
    in_arrears = [
        v
        for v in (
            _tenancy_view(store, r, on)
            for r in store.all(
                "SELECT * FROM tenancies WHERE status = 'active' ORDER BY id"
            )
        )
        if int(v["arrears_cents"]) > 0
    ]
    unbilled = []
    for row in store.all("SELECT * FROM tenancies WHERE status = 'active' ORDER BY id"):
        periods = store.all(
            "SELECT * FROM tenancy_rent_periods WHERE tenancy_id = ?"
            " AND period_start <= ?",
            (row["id"], on.isoformat()),
        )
        owed = sum(
            int(p["amount_cents"])
            for p in periods
            if find_charge_invoice(store, "tenancy_rent", int(p["id"])) is None
        )
        if owed:
            view = _tenancy_view(store, row, on)
            view["unbilled_rent_cents"] = owed
            unbilled.append(view)
    vacant = [
        _unit_view(store, r, on)
        for r in store.all(
            "SELECT * FROM station_units WHERE status = 'available' ORDER BY code"
        )
        if _unit_view(store, r, on)["occupied_by"] is None
    ]
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "expiring_tenancies": expiring,
        "tenancies_in_arrears": in_arrears,
        "unbilled_rent": unbilled,
        "vacant_units": vacant,
    }


def tenancies_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT * FROM tenancies WHERE starts_on <= ? AND ends_on >= ?" " ORDER BY id",
        (to_date.isoformat(), from_date.isoformat()),
    )
    views = [_tenancy_view(store, r, to_date) for r in rows]
    units = store.all("SELECT * FROM station_units WHERE status = 'available'")
    occupied = sum(
        1 for u in units if _unit_view(store, u, to_date)["occupied_by"] is not None
    )
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "tenancies": len(views),
        "active": sum(1 for v in views if v["status"] == "active"),
        "rent_roll_monthly_cents": sum(
            int(v["monthly_rent_cents"]) for v in views if v["status"] == "active"
        ),
        "rent_invoiced_cents": sum(int(v["rent_invoiced_cents"]) for v in views),
        "arrears_cents": sum(int(v["arrears_cents"]) for v in views),
        "deposits_held_cents": sum(
            int(v["deposit_cents"]) for v in views if v["status"] == "active"
        ),
        "units": len(units),
        "units_occupied": occupied,
        "occupancy_percent": (
            round(100.0 * occupied / len(units), 1) if units else None
        ),
        "tenancy_list": views,
    }
