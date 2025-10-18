"""Gift vouchers: sold value, spent in parts, never spent twice.

A voucher is a liability from the day it is sold until the day it is
spent, expires or is cancelled, and the balance is the whole story:
redemptions draw it down in a ledger, each one naming what it paid
for. Redeeming against an invoice really pays that invoice (method
``voucher``, reference the voucher code) inside the same transaction,
so the voucher ledger and the invoice can never disagree; redeeming
against a ticket booking records the payment against that booking,
capped at what the booking still owes beyond earlier voucher
redemptions. A cancelled booking or a void/paid invoice takes no
voucher money.

Vouchers run for a set number of months from issue (twelve unless
asked otherwise) and are redeemable up to and including the expiry
date. The sweep expires what is left after that date; the unspent
balance is breakage, reported as such. A purchaser may cancel within
a 14-day cooling-off window for a refund of the unspent balance;
after that the voucher stands. Vouchers are transferable — the
recipient name can be changed while the voucher is live.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from .billing import get_invoice, pay_invoice
from .errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
    conflict_or_validation,
)
from .mutations import require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso
from .tickets import get_booking
from .values import (
    add_months,
    format_money,
    normalize_code,
    require_int_range,
    require_text,
)

VOUCHER_STATUSES = ("active", "exhausted", "expired", "cancelled")
TARGET_KINDS = ("booking", "invoice")
DEFAULT_MONTHS = 12
COOLING_OFF_DAYS = 14
MIN_FACE_CENTS = 100
MAX_FACE_CENTS = 200_000


def get_voucher(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "gift_vouchers",
        "code",
        ref,
        normalize=lambda v: normalize_code(v, what="voucher code"),
    )
    if row is None:
        raise NotFoundError(f"no such gift voucher: {ref!r}")
    return row


def _voucher_view(
    store: Store, row: dict[str, Any], on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    expires = date.fromisoformat(row["expires_on"])
    redemptions = store.all(
        "SELECT * FROM voucher_redemptions WHERE voucher_id = ?"
        " ORDER BY redeemed_on, id",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "purchaser_name": row["purchaser_name"],
        "recipient_name": row["recipient_name"],
        "contact": row["contact"] or None,
        "face_cents": row["face_cents"],
        "balance_cents": row["balance_cents"],
        "balance": format_money(int(row["balance_cents"])),
        "issued_on": row["issued_on"],
        "expires_on": row["expires_on"],
        "days_left": (expires - on).days,
        "status": row["status"],
        "redeemable": row["status"] == "active" and on <= expires,
        "cancelled_on": row["cancelled_on"],
        "refund_cents": row["refund_cents"],
        "redemptions": [
            {
                "amount_cents": r["amount_cents"],
                "target_kind": r["target_kind"],
                "target": (
                    get_booking(store, int(r["booking_id"]))["reference"]
                    if r["booking_id"] is not None
                    else get_invoice(store, int(r["invoice_id"]))["code"]
                ),
                "redeemed_on": r["redeemed_on"],
                "notes": r["notes"] or None,
            }
            for r in redemptions
        ],
    }


def issue_voucher(
    store: Store,
    actor: str | None,
    *,
    purchaser_name: str,
    recipient_name: str,
    face_cents: int,
    contact: str = "",
    months: int = DEFAULT_MONTHS,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    purchaser_name = require_text(purchaser_name, what="purchaser name", max_len=120)
    recipient_name = require_text(recipient_name, what="recipient name", max_len=120)
    require_int_range(
        face_cents, what="face value cents", low=MIN_FACE_CENTS, high=MAX_FACE_CENTS
    )
    require_int_range(months, what="validity months", low=1, high=36)
    on = on or date.today()
    with store.write():
        code = next_code(store, "gift_vouchers", "GIFT")
        try:
            voucher_id = store.execute(
                "INSERT INTO gift_vouchers (code, purchaser_name,"
                " recipient_name, contact, face_cents, balance_cents,"
                " issued_on, expires_on, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    purchaser_name,
                    recipient_name,
                    contact.strip(),
                    face_cents,
                    face_cents,
                    on.isoformat(),
                    add_months(on, months).isoformat(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"voucher code already exists: {code}"
            ) from exc
        store.audit(
            actor,
            "voucher.issue",
            "gift_voucher",
            voucher_id,
            {"code": code, "face_cents": face_cents},
        )
        return _voucher_view(store, get_voucher(store, voucher_id), on)


def list_vouchers(
    store: Store, *, status: str | None = None, on: date | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in VOUCHER_STATUSES:
        raise ValidationError(f"unknown voucher status: {status!r}")
    sql = "SELECT * FROM gift_vouchers"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY issued_on, code"
    return [_voucher_view(store, row, on) for row in store.all(sql, params)]


def show_voucher(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _voucher_view(store, get_voucher(store, ref), on)


def _booking_voucher_paid(store: Store, booking_id: int) -> int:
    row = store.one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS cents"
        " FROM voucher_redemptions WHERE booking_id = ?",
        (booking_id,),
    )
    return int(row["cents"]) if row else 0


def redeem_voucher(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    amount_cents: int,
    booking_ref: str | int | None = None,
    invoice_ref: str | int | None = None,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Spend part (or all) of a voucher on a booking or an invoice."""
    actor = require_actor(actor)
    require_int_range(amount_cents, what="amount cents", low=1, high=MAX_FACE_CENTS)
    if (booking_ref is None) == (invoice_ref is None):
        raise ValidationError("redeem against exactly one of --booking/--invoice")
    on = on or date.today()
    with store.write():
        row = get_voucher(store, ref)
        if row["status"] != "active":
            raise ConflictError(f"voucher {row['code']} is {row['status']}")
        if on < date.fromisoformat(row["issued_on"]):
            raise ValidationError("redemption cannot precede issue")
        if on > date.fromisoformat(row["expires_on"]):
            raise ConflictError(
                f"voucher {row['code']} expired {row['expires_on']};"
                " run voucher sweep"
            )
        if amount_cents > int(row["balance_cents"]):
            raise ConflictError(
                f"voucher {row['code']} holds"
                f" {format_money(int(row['balance_cents']))};"
                f" cannot redeem {format_money(amount_cents)}"
            )
        booking_id: int | None = None
        invoice_id: int | None = None
        target_kind = "booking" if booking_ref is not None else "invoice"
        if booking_ref is not None:
            booking = get_booking(store, booking_ref)
            if booking["status"] == "cancelled":
                raise ConflictError(f"booking {booking['reference']} is cancelled")
            owed = (
                int(booking["total_cents"])
                - int(booking["refund_cents"])
                - _booking_voucher_paid(store, int(booking["id"]))
            )
            if amount_cents > owed:
                raise ConflictError(
                    f"booking {booking['reference']} owes"
                    f" {format_money(max(owed, 0))} beyond voucher payments;"
                    f" cannot redeem {format_money(amount_cents)}"
                )
            booking_id = int(booking["id"])
            target = booking["reference"]
        elif invoice_ref is not None:
            invoice = get_invoice(store, invoice_ref)
            # Pays the invoice in this transaction; refuses void, draft
            # or already-paid invoices and any overpayment.
            pay_invoice(
                store,
                actor,
                int(invoice["id"]),
                amount_cents=amount_cents,
                method="voucher",
                reference=row["code"],
                on=on,
            )
            invoice_id = int(invoice["id"])
            target = invoice["code"]
        else:  # pragma: no cover - refused by the target check above
            raise ValidationError("redeem against exactly one target")
        store.execute(
            "INSERT INTO voucher_redemptions (voucher_id, amount_cents,"
            " target_kind, booking_id, invoice_id, redeemed_on, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                amount_cents,
                target_kind,
                booking_id,
                invoice_id,
                on.isoformat(),
                notes.strip(),
                now_iso(),
            ),
        )
        balance = int(row["balance_cents"]) - amount_cents
        store.execute(
            "UPDATE gift_vouchers SET balance_cents = ?, status = ?" " WHERE id = ?",
            (balance, "exhausted" if balance == 0 else "active", row["id"]),
        )
        store.audit(
            actor,
            "voucher.redeem",
            "gift_voucher",
            int(row["id"]),
            {
                "code": row["code"],
                "amount_cents": amount_cents,
                "target_kind": target_kind,
                "target": target,
                "balance_cents": balance,
            },
        )
        return _voucher_view(store, get_voucher(store, int(row["id"])), on)


def transfer_voucher(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    recipient_name: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    recipient_name = require_text(recipient_name, what="recipient name", max_len=120)
    on = on or date.today()
    with store.write():
        row = get_voucher(store, ref)
        if row["status"] != "active":
            raise ConflictError(f"voucher {row['code']} is {row['status']}")
        if recipient_name == row["recipient_name"]:
            raise ConflictError(
                f"voucher {row['code']} is already for {recipient_name}"
            )
        store.execute(
            "UPDATE gift_vouchers SET recipient_name = ? WHERE id = ?",
            (recipient_name, row["id"]),
        )
        store.audit(
            actor,
            "voucher.transfer",
            "gift_voucher",
            int(row["id"]),
            {"code": row["code"], "to": recipient_name},
        )
        return _voucher_view(store, get_voucher(store, int(row["id"])), on)


def cancel_voucher(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Cooling-off cancellation: unspent balance back to the purchaser."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_voucher(store, ref)
        if row["status"] != "active":
            raise ConflictError(f"voucher {row['code']} is {row['status']}")
        issued = date.fromisoformat(row["issued_on"])
        if on < issued:
            raise ValidationError("cancellation cannot precede issue")
        deadline = issued + timedelta(days=COOLING_OFF_DAYS)
        if on > deadline:
            raise ConflictError(
                f"cooling-off ended {deadline.isoformat()};"
                f" voucher {row['code']} stands until {row['expires_on']}"
            )
        refund = int(row["balance_cents"])
        store.execute(
            "UPDATE gift_vouchers SET status = 'cancelled',"
            " balance_cents = 0, cancelled_on = ?, refund_cents = ?"
            " WHERE id = ?",
            (on.isoformat(), refund, row["id"]),
        )
        store.audit(
            actor,
            "voucher.cancel",
            "gift_voucher",
            int(row["id"]),
            {"code": row["code"], "refund_cents": refund},
        )
        return _voucher_view(store, get_voucher(store, int(row["id"])), on)


def sweep_vouchers(
    store: Store, actor: str | None, *, on: date | None = None
) -> dict[str, Any]:
    """Expire live vouchers past their date; balance becomes breakage."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        rows = store.all(
            "SELECT * FROM gift_vouchers WHERE status = 'active'"
            " AND expires_on < ? ORDER BY expires_on, code",
            (on.isoformat(),),
        )
        breakage = sum(int(r["balance_cents"]) for r in rows)
        for row in rows:
            store.execute(
                "UPDATE gift_vouchers SET status = 'expired' WHERE id = ?",
                (row["id"],),
            )
        if rows:
            store.audit(
                actor,
                "voucher.sweep",
                "gift_voucher",
                None,
                {"expired": len(rows), "breakage_cents": breakage},
            )
        return {
            "on": on.isoformat(),
            "expired": [r["code"] for r in rows],
            "breakage_cents": breakage,
        }


def expiring_vouchers(
    store: Store, *, within_days: int = 30, on: date | None = None
) -> dict[str, Any]:
    """Live vouchers expiring soon with money still on them."""
    require_int_range(within_days, what="within days", low=0, high=365)
    on = on or date.today()
    horizon = on + timedelta(days=within_days)
    rows = store.all(
        "SELECT * FROM gift_vouchers WHERE status = 'active'"
        " AND expires_on BETWEEN ? AND ? ORDER BY expires_on, code",
        (on.isoformat(), horizon.isoformat()),
    )
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "vouchers": [_voucher_view(store, row, on) for row in rows],
        "balance_cents": sum(int(r["balance_cents"]) for r in rows),
    }


def voucher_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end precedes its start")
    issued = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(face_cents), 0) AS cents"
        " FROM gift_vouchers WHERE issued_on BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    redeemed = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(amount_cents), 0) AS cents"
        " FROM voucher_redemptions WHERE redeemed_on BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    breakage = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(balance_cents), 0) AS cents"
        " FROM gift_vouchers WHERE status = 'expired'"
        " AND expires_on BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    cancelled = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(refund_cents), 0) AS cents"
        " FROM gift_vouchers WHERE status = 'cancelled'"
        " AND cancelled_on BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    outstanding = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(balance_cents), 0) AS cents"
        " FROM gift_vouchers WHERE status = 'active'"
    )

    def pair(row: dict[str, Any] | None) -> tuple[int, int]:
        return (int(row["n"]), int(row["cents"])) if row else (0, 0)

    issued_n, issued_cents = pair(issued)
    redeemed_n, redeemed_cents = pair(redeemed)
    breakage_n, breakage_cents = pair(breakage)
    cancelled_n, refund_cents = pair(cancelled)
    live_n, live_cents = pair(outstanding)
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "issued": issued_n,
        "issued_face_cents": issued_cents,
        "redemptions": redeemed_n,
        "redeemed_cents": redeemed_cents,
        "expired": breakage_n,
        "breakage_cents": breakage_cents,
        "cancelled": cancelled_n,
        "refund_cents": refund_cents,
        "outstanding_vouchers": live_n,
        "outstanding_cents": live_cents,
    }
