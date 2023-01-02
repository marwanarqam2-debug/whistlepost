"""Locomotive hires: visiting engines and engines away.

Galas run on other people's locomotives, and a good engine earns
its keep on a neighbour's line between turns.  A hire books one
locomotive to one customer -- the owner when hiring in, the hirer
when hiring out -- for a date range at a daily rate plus a one-off
transport charge.  The same locomotive cannot be promised twice:
overlapping live hires are refused.

Arrival starts the clock; return stops it and raises the invoice
in the same transaction -- billable days are the days actually
held, arrival to return inclusive, so an engine kept a week late
is billed for the week.  The charge goes through the once-only
invoice wiring, so re-running the return cannot double-bill.
Cancelling before arrival charges by notice given: thirty days or
more free, a week or more a quarter of the booked value, inside a
week half.  Steamings worked during the hire are counted from the
shed book, so the report can say what the visit actually did.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import find_charge_invoice, get_customer, issue_charge_invoice, next_code
from .errors import ConflictError, NotFoundError, ValidationError
from .mutations import require_actor
from .stock import get_locomotive
from .store import Store, lookup_code_or_id, now_iso
from .values import format_money, require_int_range, require_text

DIRECTIONS = ("in", "out")
STATUSES = ("booked", "active", "returned", "cancelled")
INVOICE_DUE_DAYS = 14


def get_hire(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "locomotive_hires", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such locomotive hire: {ref!r}")
    return row


def _booked_days(row: dict[str, Any]) -> int:
    start = date.fromisoformat(str(row["starts_on"]))
    end = date.fromisoformat(str(row["ends_on"]))
    return (end - start).days + 1


def _billable_days(row: dict[str, Any]) -> int | None:
    if row["arrived_on"] is None or row["returned_on"] is None:
        return None
    arrived = date.fromisoformat(str(row["arrived_on"]))
    returned = date.fromisoformat(str(row["returned_on"]))
    return (returned - arrived).days + 1


def _steaming_days(store: Store, row: dict[str, Any]) -> int:
    start = row["arrived_on"] or row["starts_on"]
    end = row["returned_on"] or row["ends_on"]
    found = store.one(
        "SELECT COUNT(*) AS n FROM steamings WHERE locomotive_id = ?"
        " AND status != 'cancelled' AND steaming_date BETWEEN ? AND ?",
        (row["locomotive_id"], start, end),
    )
    return int(found["n"]) if found else 0


def _view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    loco = get_locomotive(store, int(row["locomotive_id"]))
    customer = get_customer(store, int(row["customer_id"]))
    booked_total = _booked_days(row) * int(row["daily_rate_cents"]) + int(
        row["transport_cents"]
    )
    billable = _billable_days(row)
    invoice = find_charge_invoice(store, "hire_fee", int(row["id"]))
    cancel_invoice = find_charge_invoice(store, "hire_cancellation", int(row["id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "locomotive": loco["number"],
        "locomotive_name": loco["name"],
        "customer": customer["code"],
        "direction": row["direction"],
        "status": row["status"],
        "starts_on": row["starts_on"],
        "ends_on": row["ends_on"],
        "booked_days": _booked_days(row),
        "daily_rate": format_money(int(row["daily_rate_cents"])),
        "daily_rate_cents": row["daily_rate_cents"],
        "transport_cents": row["transport_cents"],
        "booked_total_cents": booked_total,
        "arrived_on": row["arrived_on"],
        "returned_on": row["returned_on"],
        "billable_days": billable,
        "billed_cents": (
            billable * int(row["daily_rate_cents"]) + int(row["transport_cents"])
            if billable is not None
            else None
        ),
        "steaming_days": _steaming_days(store, row),
        "cancelled_on": row["cancelled_on"],
        "cancel_reason": row["cancel_reason"] or None,
        "cancellation_fee_cents": row["cancellation_fee_cents"],
        "invoice": invoice["code"] if invoice is not None else None,
        "cancellation_invoice": (
            cancel_invoice["code"] if cancel_invoice is not None else None
        ),
        "notes": row["notes"] or None,
    }


def book_hire(
    store: Store,
    actor: str | None,
    *,
    locomotive_ref: str | int,
    customer_ref: str | int,
    direction: str,
    starts_on: date,
    ends_on: date,
    daily_rate_cents: int,
    transport_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if direction not in DIRECTIONS:
        raise ValidationError(f"direction must be one of {', '.join(DIRECTIONS)}")
    if ends_on < starts_on:
        raise ValidationError("the hire ends before it starts")
    require_int_range(daily_rate_cents, what="daily rate cents", low=1, high=100_000_000)
    require_int_range(transport_cents, what="transport cents", low=0, high=100_000_000)
    with store.write():
        loco = get_locomotive(store, locomotive_ref)
        customer = get_customer(store, customer_ref)
        if customer["status"] != "active":
            raise ConflictError(
                f"customer {customer['code']} is {customer['status']};"
                " hires are booked with active customers"
            )
        if loco["status"] == "withdrawn":
            raise ConflictError(
                f"{loco['number']} is withdrawn; it is not going anywhere"
            )
        clash = store.one(
            "SELECT code, starts_on, ends_on FROM locomotive_hires"
            " WHERE locomotive_id = ? AND status IN ('booked', 'active')"
            " AND starts_on <= ? AND ends_on >= ?",
            (loco["id"], ends_on.isoformat(), starts_on.isoformat()),
        )
        if clash is not None:
            raise ConflictError(
                f"{loco['number']} is already promised to hire"
                f" {clash['code']} ({clash['starts_on']} to {clash['ends_on']})"
            )
        code = next_code(store, "locomotive_hires", "HIR")
        hire_id = store.execute(
            "INSERT INTO locomotive_hires (code, locomotive_id,"
            " customer_id, direction, starts_on, ends_on,"
            " daily_rate_cents, transport_cents, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                loco["id"],
                customer["id"],
                direction,
                starts_on.isoformat(),
                ends_on.isoformat(),
                daily_rate_cents,
                transport_cents,
                notes.strip(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "hire.book",
            "locomotive_hire",
            hire_id,
            {"code": code, "locomotive": loco["number"], "direction": direction},
        )
        return _view(store, get_hire(store, hire_id))


def arrive_hire(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_hire(store, ref)
        if row["status"] != "booked":
            raise ConflictError(
                f"hire {row['code']} is {row['status']}; only a booked"
                " hire arrives"
            )
        store.execute(
            "UPDATE locomotive_hires SET status = 'active', arrived_on = ?"
            " WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "hire.arrive",
            "locomotive_hire",
            int(row["id"]),
            {"code": row["code"], "arrived_on": on.isoformat()},
        )
        return _view(store, get_hire(store, int(row["id"])))


def return_hire(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_hire(store, ref)
        if row["status"] != "active":
            raise ConflictError(
                f"hire {row['code']} is {row['status']}; only an active"
                " hire is returned"
            )
        if on.isoformat() < str(row["arrived_on"]):
            raise ValidationError("the engine cannot go back before it arrived")
        store.execute(
            "UPDATE locomotive_hires SET status = 'returned',"
            " returned_on = ? WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
        row = get_hire(store, int(row["id"]))
        billable = _billable_days(row) or 0
        total = billable * int(row["daily_rate_cents"]) + int(row["transport_cents"])
        loco = get_locomotive(store, int(row["locomotive_id"]))
        invoice = issue_charge_invoice(
            store,
            actor,
            customer_id=int(row["customer_id"]),
            source_type="hire_fee",
            source_id=int(row["id"]),
            description=(
                f"Hire {row['code']}: {loco['number']} for {billable} days"
                f" at {format_money(int(row['daily_rate_cents']))}/day"
                + (
                    f" plus transport {format_money(int(row['transport_cents']))}"
                    if row["transport_cents"]
                    else ""
                )
            ),
            amount_cents=total,
            on=on,
            due_on=on + timedelta(days=INVOICE_DUE_DAYS),
        )
        store.audit(
            actor,
            "hire.return",
            "locomotive_hire",
            int(row["id"]),
            {"code": row["code"], "billable_days": billable, "total_cents": total},
        )
        view = _view(store, row)
        view["invoice_detail"] = invoice
        return view


def cancellation_fee_percent(notice_days: int) -> int:
    if notice_days >= 30:
        return 0
    if notice_days >= 7:
        return 25
    return 50


def cancel_hire(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="cancellation reason")
    on = on or date.today()
    with store.write():
        row = get_hire(store, ref)
        if row["status"] != "booked":
            raise ConflictError(
                f"hire {row['code']} is {row['status']}; an engine"
                " already here is returned, not cancelled"
            )
        notice = (date.fromisoformat(str(row["starts_on"])) - on).days
        percent = cancellation_fee_percent(notice)
        booked_total = _booked_days(row) * int(row["daily_rate_cents"]) + int(
            row["transport_cents"]
        )
        fee = booked_total * percent // 100
        store.execute(
            "UPDATE locomotive_hires SET status = 'cancelled',"
            " cancelled_on = ?, cancel_reason = ?,"
            " cancellation_fee_cents = ? WHERE id = ?",
            (on.isoformat(), reason, fee, row["id"]),
        )
        if fee > 0:
            loco = get_locomotive(store, int(row["locomotive_id"]))
            issue_charge_invoice(
                store,
                actor,
                customer_id=int(row["customer_id"]),
                source_type="hire_cancellation",
                source_id=int(row["id"]),
                description=(
                    f"Hire {row['code']} cancellation ({loco['number']},"
                    f" {notice} days notice, {percent}% of booked value)"
                ),
                amount_cents=fee,
                on=on,
                due_on=on + timedelta(days=INVOICE_DUE_DAYS),
            )
        store.audit(
            actor,
            "hire.cancel",
            "locomotive_hire",
            int(row["id"]),
            {"code": row["code"], "notice_days": notice, "fee_cents": fee},
        )
        return _view(store, get_hire(store, int(row["id"])))


def list_hires(
    store: Store,
    *,
    status: str | None = None,
    direction: str | None = None,
    locomotive_ref: str | int | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    if direction is not None and direction not in DIRECTIONS:
        raise ValidationError(f"direction must be one of {', '.join(DIRECTIONS)}")
    rows = store.all("SELECT * FROM locomotive_hires ORDER BY starts_on, id")
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    if direction is not None:
        rows = [r for r in rows if r["direction"] == direction]
    if locomotive_ref is not None:
        loco = get_locomotive(store, locomotive_ref)
        rows = [r for r in rows if int(r["locomotive_id"]) == int(loco["id"])]
    return [_view(store, r) for r in rows]


def show_hire(store: Store, ref: str | int) -> dict[str, Any]:
    return _view(store, get_hire(store, ref))


def hires_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT * FROM locomotive_hires WHERE starts_on BETWEEN ? AND ?"
        " ORDER BY id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    views = [_view(store, r) for r in rows]
    returned = [v for v in views if v["status"] == "returned"]
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "hires": len(views),
        "hired_in": sum(1 for v in views if v["direction"] == "in"),
        "hired_out": sum(1 for v in views if v["direction"] == "out"),
        "returned": len(returned),
        "cancelled": sum(1 for v in views if v["status"] == "cancelled"),
        "billed_cents": sum(int(v["billed_cents"] or 0) for v in returned),
        "cancellation_fees_cents": sum(
            int(v["cancellation_fee_cents"]) for v in views
        ),
        "steaming_days": sum(int(v["steaming_days"]) for v in views),
        "hire_list": views,
    }
