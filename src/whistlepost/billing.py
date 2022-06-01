"""Customers and invoicing: who owes the railway money, and for what.

An invoice is drafted with lines, issued with a due date, then paid in
one or more payments; overpayment is refused so a balance can never go
negative, and voiding is only possible before any money has moved.
Lines raised by another domain (a charter deposit, say) carry a
``source_type``/``source_id`` pair guarded by a partial unique index,
so the same charge can never be invoiced twice however often the
issuing step is retried. Overdue is derived from the due date, never
stored, so it cannot drift out of step with the calendar.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from .errors import ConflictError, NotFoundError, TransitionError, ValidationError
from .mutations import check_transition, require_actor
from .schema import INVOICE_SOURCE_TYPES
from .store import Store, lookup_code_or_id, now_iso
from .values import format_money, normalize_code, require_int_range, require_text

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
CUSTOMER_KINDS = ("individual", "organisation")
PAYMENT_METHODS = ("card", "cash", "bank", "cheque", "voucher")
INVOICE_STATUSES = ("draft", "issued", "part_paid", "paid", "void")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("issued", "void"),
    "issued": ("part_paid", "paid", "void"),
    "part_paid": ("paid",),
    "paid": (),
    "void": (),
}
DEFAULT_DUE_DAYS = 14


def next_code(store: Store, table: str, prefix: str) -> str:
    row = store.one(f"SELECT COUNT(*) AS n FROM {table}")  # noqa: S608
    n = int(row["n"]) + 1 if row else 1
    while store.one(
        f"SELECT id FROM {table} WHERE code = ?",  # noqa: S608
        (f"{prefix}{n:04d}",),
    ):
        n += 1
    return f"{prefix}{n:04d}"


def get_customer(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(store, "customers", "code", ref, normalize=normalize_code)
    if row is None:
        raise NotFoundError(f"no such customer: {ref!r}")
    return row


def _customer_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    outstanding = _outstanding_cents(store, row["id"])
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "email": row["email"],
        "phone": row["phone"],
        "kind": row["kind"],
        "status": row["status"],
        "outstanding_cents": outstanding,
        "outstanding": format_money(outstanding),
    }


def _outstanding_cents(store: Store, customer_id: int) -> int:
    row = store.one(
        "SELECT COALESCE(SUM(l.amount_cents), 0) AS total"
        " FROM invoice_lines l JOIN invoices i ON i.id = l.invoice_id"
        " WHERE i.customer_id = ? AND i.status IN ('issued', 'part_paid')",
        (customer_id,),
    )
    paid = store.one(
        "SELECT COALESCE(SUM(p.amount_cents), 0) AS total"
        " FROM invoice_payments p JOIN invoices i ON i.id = p.invoice_id"
        " WHERE i.customer_id = ? AND i.status IN ('issued', 'part_paid')",
        (customer_id,),
    )
    return int(row["total"] if row else 0) - int(paid["total"] if paid else 0)


def add_customer(
    store: Store,
    actor: str | None,
    *,
    name: str,
    email: str = "",
    phone: str = "",
    kind: str = "individual",
    code: str | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    name = require_text(name, what="customer name", max_len=120)
    email = email.strip()
    if email and not _EMAIL_RE.match(email):
        raise ValidationError(f"invalid email: {email!r}")
    phone = phone.strip()
    if len(phone) > 40:
        raise ValidationError("phone is longer than 40 characters")
    if kind not in CUSTOMER_KINDS:
        raise ValidationError(f"kind must be one of {CUSTOMER_KINDS}: {kind!r}")
    with store.write():
        customer_code = (
            normalize_code(code, what="customer code")
            if code
            else next_code(store, "customers", "C")
        )
        if store.one("SELECT id FROM customers WHERE code = ?", (customer_code,)):
            raise ConflictError(f"customer code {customer_code} already exists")
        customer_id = store.execute(
            "INSERT INTO customers (code, name, email, phone, kind, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (customer_code, name, email, phone, kind, now_iso()),
        )
        store.audit(
            actor, "customer.add", "customer", customer_id, {"code": customer_code}
        )
        return _customer_view(store, get_customer(store, customer_id))


def set_customer_status(
    store: Store, actor: str | None, ref: str | int, status: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    if status not in ("active", "blocked"):
        raise ValidationError(f"unknown customer status: {status!r}")
    with store.write():
        row = get_customer(store, ref)
        if row["status"] == status:
            raise ConflictError(f"customer {row['code']} is already {status}")
        store.execute(
            "UPDATE customers SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "customer.status",
            "customer",
            row["id"],
            {"from": row["status"], "to": status},
        )
        return _customer_view(store, get_customer(store, row["id"]))


def list_customers(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in ("active", "blocked"):
        raise ValidationError(f"unknown customer status: {status!r}")
    sql = "SELECT * FROM customers WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY code"
    return [_customer_view(store, r) for r in store.all(sql, tuple(params))]


def show_customer(store: Store, ref: str | int) -> dict[str, Any]:
    return _customer_view(store, get_customer(store, ref))


def get_invoice(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(store, "invoices", "code", ref, normalize=normalize_code)
    if row is None:
        raise NotFoundError(f"no such invoice: {ref!r}")
    return row


def _invoice_totals(store: Store, invoice_id: int) -> tuple[int, int]:
    total = store.one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS cents"
        " FROM invoice_lines WHERE invoice_id = ?",
        (invoice_id,),
    )
    paid = store.one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS cents"
        " FROM invoice_payments WHERE invoice_id = ?",
        (invoice_id,),
    )
    return (
        int(total["cents"]) if total else 0,
        int(paid["cents"]) if paid else 0,
    )


def _invoice_view(
    store: Store, row: dict[str, Any], on: date, *, detail: bool = False
) -> dict[str, Any]:
    customer = get_customer(store, row["customer_id"])
    total, paid = _invoice_totals(store, row["id"])
    balance = total - paid if row["status"] != "void" else 0
    overdue = (
        row["status"] in ("issued", "part_paid")
        and row["due_on"] is not None
        and row["due_on"] < on.isoformat()
    )
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "customer": customer["code"],
        "customer_name": customer["name"],
        "status": row["status"],
        "issued_on": row["issued_on"],
        "due_on": row["due_on"],
        "total_cents": total,
        "total": format_money(total),
        "paid_cents": paid,
        "balance_cents": balance,
        "balance": format_money(balance),
        "overdue": overdue,
    }
    if detail:
        view["lines"] = [
            {
                "id": line["id"],
                "source_type": line["source_type"],
                "source_id": line["source_id"],
                "description": line["description"],
                "quantity": line["quantity"],
                "unit_cents": line["unit_cents"],
                "amount_cents": line["amount_cents"],
            }
            for line in store.all(
                "SELECT * FROM invoice_lines WHERE invoice_id = ? ORDER BY id",
                (row["id"],),
            )
        ]
        view["payments"] = [
            {
                "id": payment["id"],
                "amount_cents": payment["amount_cents"],
                "method": payment["method"],
                "reference": payment["reference"],
                "on_date": payment["on_date"],
            }
            for payment in store.all(
                "SELECT * FROM invoice_payments WHERE invoice_id = ? ORDER BY id",
                (row["id"],),
            )
        ]
        view["void_reason"] = row["void_reason"]
    return view


def _insert_invoice(
    store: Store,
    actor: str,
    customer_id: int,
    *,
    issued_on: date | None,
    due_on: date | None,
) -> int:
    code = next_code(store, "invoices", "INV")
    status = "issued" if issued_on is not None else "draft"
    invoice_id = store.execute(
        "INSERT INTO invoices (code, customer_id, status, issued_on, due_on,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            code,
            customer_id,
            status,
            issued_on.isoformat() if issued_on else None,
            due_on.isoformat() if due_on else None,
            now_iso(),
        ),
    )
    store.audit(actor, "invoice.create", "invoice", invoice_id, {"code": code})
    return invoice_id


def create_invoice(
    store: Store, actor: str | None, *, customer: str | int
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        row = get_customer(store, customer)
        invoice_id = _insert_invoice(
            store, actor, row["id"], issued_on=None, due_on=None
        )
        return _invoice_view(store, get_invoice(store, invoice_id), date.today())


def add_line(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    description: str,
    unit_cents: int,
    quantity: int = 1,
) -> dict[str, Any]:
    actor = require_actor(actor)
    description = require_text(description, what="line description", max_len=200)
    require_int_range(unit_cents, what="unit cents", low=0, high=100_000_000)
    require_int_range(quantity, what="quantity", low=1, high=10_000)
    with store.write():
        invoice = get_invoice(store, ref)
        if invoice["status"] != "draft":
            raise TransitionError(
                f"invoice {invoice['code']} is {invoice['status']};"
                " lines can only change while draft"
            )
        line_id = store.execute(
            "INSERT INTO invoice_lines (invoice_id, description, quantity,"
            " unit_cents, amount_cents, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                invoice["id"],
                description,
                quantity,
                unit_cents,
                quantity * unit_cents,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "invoice.line_add",
            "invoice",
            invoice["id"],
            {"line": line_id, "amount_cents": quantity * unit_cents},
        )
        return _invoice_view(
            store, get_invoice(store, invoice["id"]), date.today(), detail=True
        )


def issue_invoice(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    on: date | None = None,
    due_days: int = DEFAULT_DUE_DAYS,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(due_days, what="due days", low=0, high=365)
    with store.write():
        invoice = get_invoice(store, ref)
        check_transition("invoice", invoice["status"], "issued", _TRANSITIONS)
        total, _paid = _invoice_totals(store, invoice["id"])
        if total <= 0:
            raise ConflictError(
                f"invoice {invoice['code']} has no chargeable lines to issue"
            )
        due = on + timedelta(days=due_days)
        store.execute(
            "UPDATE invoices SET status = 'issued', issued_on = ?, due_on = ?"
            " WHERE id = ?",
            (on.isoformat(), due.isoformat(), invoice["id"]),
        )
        store.audit(
            actor,
            "invoice.issue",
            "invoice",
            invoice["id"],
            {"total_cents": total, "due_on": due.isoformat()},
        )
        return _invoice_view(store, get_invoice(store, invoice["id"]), on, detail=True)


def issue_charge_invoice(
    store: Store,
    actor: str,
    *,
    customer_id: int,
    source_type: str,
    source_id: int,
    description: str,
    amount_cents: int,
    on: date,
    due_on: date,
) -> dict[str, Any]:
    """Raise and issue a one-line invoice for another domain's charge.

    The caller owns the surrounding transaction and the actor check.
    Refuses if this charge was already invoiced (once-only wiring).
    """
    if source_type not in INVOICE_SOURCE_TYPES:
        raise ValidationError(f"unknown invoice source type: {source_type!r}")
    require_int_range(amount_cents, what="amount cents", low=1, high=100_000_000)
    existing = store.one(
        "SELECT invoice_id FROM invoice_lines"
        " WHERE source_type = ? AND source_id = ?",
        (source_type, source_id),
    )
    if existing is not None:
        raise ConflictError(f"{source_type} for record {source_id} is already invoiced")
    invoice_id = _insert_invoice(store, actor, customer_id, issued_on=on, due_on=due_on)
    store.execute(
        "INSERT INTO invoice_lines (invoice_id, source_type, source_id,"
        " description, quantity, unit_cents, amount_cents, created_at)"
        " VALUES (?, ?, ?, ?, 1, ?, ?, ?)",
        (
            invoice_id,
            source_type,
            source_id,
            require_text(description, what="line description", max_len=200),
            amount_cents,
            amount_cents,
            now_iso(),
        ),
    )
    store.audit(
        actor,
        "invoice.issue",
        "invoice",
        invoice_id,
        {
            "source_type": source_type,
            "source_id": source_id,
            "total_cents": amount_cents,
            "due_on": due_on.isoformat(),
        },
    )
    return _invoice_view(store, get_invoice(store, invoice_id), on, detail=True)


def find_charge_invoice(
    store: Store, source_type: str, source_id: int
) -> dict[str, Any] | None:
    """The invoice row carrying a domain charge, if one was raised."""
    return store.one(
        "SELECT i.* FROM invoices i JOIN invoice_lines l"
        " ON l.invoice_id = i.id"
        " WHERE l.source_type = ? AND l.source_id = ?",
        (source_type, source_id),
    )


def apply_credit(
    store: Store,
    actor: str,
    invoice_id: int,
    *,
    amount_cents: int,
    description: str,
) -> dict[str, Any]:
    """Credit an issued invoice (negative line), settling its balance.

    Used when a charge is cancelled after part-payment: the credit
    extinguishes the unpaid remainder so only money that actually
    moved remains on the invoice. The caller owns the transaction.
    """
    require_int_range(amount_cents, what="credit cents", low=1, high=100_000_000)
    invoice = get_invoice(store, invoice_id)
    if invoice["status"] not in ("issued", "part_paid"):
        raise TransitionError(
            f"invoice {invoice['code']} is {invoice['status']};"
            " only an issued invoice can be credited"
        )
    total, paid = _invoice_totals(store, invoice_id)
    if amount_cents > total - paid:
        raise ConflictError(
            f"credit {format_money(amount_cents)} exceeds the balance"
            f" {format_money(total - paid)} on invoice {invoice['code']}"
        )
    store.execute(
        "INSERT INTO invoice_lines (invoice_id, description, quantity,"
        " unit_cents, amount_cents, created_at) VALUES (?, ?, 1, ?, ?, ?)",
        (
            invoice_id,
            require_text(description, what="line description", max_len=200),
            -amount_cents,
            -amount_cents,
            now_iso(),
        ),
    )
    new_total = total - amount_cents
    new_status = "paid" if paid == new_total else ("part_paid" if paid else "issued")
    store.execute(
        "UPDATE invoices SET status = ? WHERE id = ?", (new_status, invoice_id)
    )
    store.audit(
        actor,
        "invoice.credit",
        "invoice",
        invoice_id,
        {"amount_cents": amount_cents, "status": new_status},
    )
    return _invoice_view(
        store, get_invoice(store, invoice_id), date.today(), detail=True
    )


def pay_invoice(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    amount_cents: int,
    method: str = "bank",
    reference: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(amount_cents, what="amount cents", low=1, high=100_000_000)
    if method not in PAYMENT_METHODS:
        raise ValidationError(f"method must be one of {PAYMENT_METHODS}: {method!r}")
    reference = reference.strip()
    if len(reference) > 80:
        raise ValidationError("reference is longer than 80 characters")
    on = on or date.today()
    with store.write():
        invoice = get_invoice(store, ref)
        if invoice["status"] not in ("issued", "part_paid"):
            raise TransitionError(
                f"invoice {invoice['code']} is {invoice['status']};"
                " only an issued invoice can be paid"
            )
        total, paid = _invoice_totals(store, invoice["id"])
        balance = total - paid
        if amount_cents > balance:
            raise ConflictError(
                f"payment {format_money(amount_cents)} exceeds the balance"
                f" {format_money(balance)} on invoice {invoice['code']}"
            )
        payment_id = store.execute(
            "INSERT INTO invoice_payments (invoice_id, amount_cents, method,"
            " reference, on_date, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (invoice["id"], amount_cents, method, reference, on.isoformat(), now_iso()),
        )
        new_status = "paid" if paid + amount_cents == total else "part_paid"
        store.execute(
            "UPDATE invoices SET status = ? WHERE id = ?",
            (new_status, invoice["id"]),
        )
        store.audit(
            actor,
            "invoice.pay",
            "invoice",
            invoice["id"],
            {"payment": payment_id, "amount_cents": amount_cents, "status": new_status},
        )
        return _invoice_view(store, get_invoice(store, invoice["id"]), on, detail=True)


def void_invoice(
    store: Store, actor: str | None, ref: str | int, *, reason: str = ""
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = reason.strip()
    if len(reason) > 200:
        raise ValidationError("void reason is longer than 200 characters")
    with store.write():
        invoice = get_invoice(store, ref)
        check_transition("invoice", invoice["status"], "void", _TRANSITIONS)
        _total, paid = _invoice_totals(store, invoice["id"])
        if paid:
            raise ConflictError(
                f"invoice {invoice['code']} has payments and cannot be voided"
            )
        store.execute(
            "UPDATE invoices SET status = 'void', void_reason = ? WHERE id = ?",
            (reason, invoice["id"]),
        )
        store.audit(actor, "invoice.void", "invoice", invoice["id"], {"reason": reason})
        return _invoice_view(
            store, get_invoice(store, invoice["id"]), date.today(), detail=True
        )


def settle_charge_invoices(
    store: Store,
    actor: str,
    *,
    customer_id: int,
    charges: list[tuple[str, int]],
    fee_cents: int,
    cancellation_source_type: str,
    cancellation_source_id: int,
    description: str,
    on: date,
) -> tuple[int, int]:
    """Settle a cancelled booking's charge invoices against its fee.

    Each charge invoice (deposit, balance) is voided if nothing was
    paid or credited down to the money that actually moved. The caller
    owns the transaction. Returns ``(paid_cents, refund_due_cents)``;
    if the fee exceeds what was paid, the shortfall is invoiced once
    under the cancellation source type.
    """
    require_int_range(fee_cents, what="fee cents", low=0, high=100_000_000)
    paid = 0
    for source_type, source_id in charges:
        invoice = find_charge_invoice(store, source_type, source_id)
        if invoice is None:
            continue
        view = show_invoice(store, invoice["id"], on=on)
        paid += int(view["paid_cents"])
        balance = int(view["balance_cents"])
        if balance > 0 and int(view["paid_cents"]) == 0:
            void_invoice(store, actor, invoice["id"], reason=description)
        elif balance > 0:
            apply_credit(
                store,
                actor,
                invoice["id"],
                amount_cents=balance,
                description=f"Credit: {description}",
            )
    refund_due = paid - fee_cents if paid > fee_cents else 0
    if fee_cents > paid:
        issue_charge_invoice(
            store,
            actor,
            customer_id=customer_id,
            source_type=cancellation_source_type,
            source_id=cancellation_source_id,
            description=description,
            amount_cents=fee_cents - paid,
            on=on,
            due_on=on + timedelta(days=DEFAULT_DUE_DAYS),
        )
    return paid, refund_due


def list_invoices(
    store: Store,
    *,
    status: str | None = None,
    customer: str | int | None = None,
    overdue_only: bool = False,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None and status not in INVOICE_STATUSES:
        raise ValidationError(f"unknown invoice status: {status!r}")
    sql = "SELECT * FROM invoices WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if customer is not None:
        sql += " AND customer_id = ?"
        params.append(get_customer(store, customer)["id"])
    if overdue_only:
        sql += (
            " AND status IN ('issued', 'part_paid')"
            " AND due_on IS NOT NULL AND due_on < ?"
        )
        params.append(on.isoformat())
    sql += " ORDER BY code"
    return [_invoice_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_invoice(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _invoice_view(
        store, get_invoice(store, ref), on or date.today(), detail=True
    )


def billing_report(
    store: Store, *, from_date: date, to_date: date, on: date | None = None
) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    on = on or date.today()
    invoiced = store.one(
        "SELECT COALESCE(SUM(l.amount_cents), 0) AS cents"
        " FROM invoice_lines l JOIN invoices i ON i.id = l.invoice_id"
        " WHERE i.issued_on BETWEEN ? AND ? AND i.status <> 'void'",
        (from_date.isoformat(), to_date.isoformat()),
    )
    collected = store.one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS cents, COUNT(*) AS n"
        " FROM invoice_payments WHERE on_date BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_status = {status: 0 for status in INVOICE_STATUSES}
    for row in store.all("SELECT status, COUNT(*) AS n FROM invoices GROUP BY status"):
        by_status[row["status"]] = int(row["n"])
    overdue = list_invoices(store, overdue_only=True, on=on)
    outstanding = sum(
        int(inv["balance_cents"])
        for inv in list_invoices(store, on=on)
        if inv["status"] in ("issued", "part_paid")
    )
    overdue_cents = sum(int(inv["balance_cents"]) for inv in overdue)
    invoiced_cents = int(invoiced["cents"]) if invoiced else 0
    collected_cents = int(collected["cents"]) if collected else 0
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "invoiced_cents": invoiced_cents,
        "invoiced": format_money(invoiced_cents),
        "collected_cents": collected_cents,
        "collected": format_money(collected_cents),
        "payments": int(collected["n"]) if collected else 0,
        "outstanding_cents": outstanding,
        "outstanding": format_money(outstanding),
        "overdue_count": len(overdue),
        "overdue_cents": overdue_cents,
        "overdue": format_money(overdue_cents),
        "invoices_by_status": by_status,
    }
