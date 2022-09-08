"""Volunteer expenses: out-of-pocket costs, claimed and repaid.

Heritage railways run on volunteers who drive to the shed, buy their
own overalls and eat on duty.  A claim records one such cost: mileage
is priced from the miles driven at a snapshotted rate per mile, every
other category is the amount actually spent, and the big ones need a
receipt reference before the railway will look at them.  A claim may
hang off the duty shift it was incurred for, in which case the claimant
must really have been signed up for that shift on that day.

Approval is a second pair of eyes: the approver is never the claimant,
may cut the amount with a reason but never raise it, and rejection
always says why.  Claims go stale -- anything incurred more than
ninety days before it is submitted is refused, because nobody can
audit last season's petrol -- and one person cannot run up more than
the monthly cap of live claims.  The due list is the treasurer's chase
list: decisions owed and payments owed, oldest first.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .mutations import check_transition, require_actor
from .shifts import get_shift
from .store import Store, lookup_code_or_id, now_iso
from .values import require_int_range, require_text

CATEGORIES = ("mileage", "travel", "meals", "uniform", "tools", "other")
STATUSES = ("submitted", "approved", "rejected", "paid", "withdrawn")
PAY_METHODS = ("bank", "cash", "cheque")
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "submitted": ("approved", "rejected", "withdrawn"),
    "approved": ("paid", "withdrawn"),
    "rejected": (),
    "paid": (),
    "withdrawn": (),
}
# Categories the railway only repays against a receipt, whatever the sum.
RECEIPT_CATEGORIES = ("uniform", "tools")
DEFAULT_RATE_CENTS_PER_MILE = 45
RECEIPT_THRESHOLD_CENTS = 2500
MEALS_CAP_CENTS = 1500
MONTHLY_CAP_CENTS = 20000
CLAIM_WINDOW_DAYS = 90
DECISION_DUE_DAYS = 14
PAYMENT_DUE_DAYS = 14
LIVE_STATUSES = ("submitted", "approved", "paid")


def get_claim(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "expense_claims", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such expense claim: {ref!r}")
    return row


def _view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    person = get_person(store, int(row["person_id"]))
    shift = None
    if row["shift_id"] is not None:
        shift = get_shift(store, int(row["shift_id"]))["code"]
    return {
        "id": row["id"],
        "code": row["code"],
        "person": person["code"],
        "person_name": person["name"],
        "shift": shift,
        "category": row["category"],
        "description": row["description"],
        "incurred_on": row["incurred_on"],
        "submitted_on": row["submitted_on"],
        "miles": (row["miles_x10"] / 10) if row["miles_x10"] is not None else None,
        "rate_cents_per_mile": row["rate_cents_per_mile"],
        "amount_cents": row["amount_cents"],
        "receipt_ref": row["receipt_ref"] or None,
        "status": row["status"],
        "approved_cents": row["approved_cents"],
        "decided_on": row["decided_on"],
        "decided_by": row["decided_by"] or None,
        "decision_reason": row["decision_reason"] or None,
        "paid_on": row["paid_on"],
        "paid_method": row["paid_method"] or None,
    }


def _month_live_total(store: Store, person_id: int, incurred: date) -> int:
    """Live claim value (approved where decided) in the incurred month."""
    row = store.one(
        "SELECT COALESCE(SUM(COALESCE(approved_cents, amount_cents)), 0) AS n"
        " FROM expense_claims WHERE person_id = ?"
        " AND status IN ('submitted', 'approved', 'paid')"
        " AND substr(incurred_on, 1, 7) = ?",
        (person_id, incurred.isoformat()[:7]),
    )
    return int(row["n"]) if row else 0


def _check_shift_link(
    store: Store, person_id: int, shift: dict[str, Any], incurred: date
) -> None:
    signup = store.one(
        "SELECT status FROM shift_signups WHERE shift_id = ? AND person_id = ?",
        (shift["id"], person_id),
    )
    if signup is None or signup["status"] in ("withdrawn", "no_show", "waitlisted"):
        raise ConflictError(
            f"claimant was not signed up for shift {shift['code']}"
            " (or did not turn up), so the cost cannot hang off it"
        )
    shift_day = date.fromisoformat(str(shift["shift_date"]))
    if abs((incurred - shift_day).days) > 1:
        raise ValidationError(
            f"expense incurred {incurred.isoformat()} is not on or beside"
            f" shift {shift['code']} on {shift['shift_date']}"
        )


def submit_claim(
    store: Store,
    actor: str | None,
    *,
    person_ref: str | int,
    category: str,
    description: str,
    incurred_on: date,
    submitted_on: date | None = None,
    amount_cents: int | None = None,
    miles_x10: int | None = None,
    rate_cents_per_mile: int = DEFAULT_RATE_CENTS_PER_MILE,
    receipt_ref: str = "",
    shift_ref: str | int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if category not in CATEGORIES:
        raise ValidationError(f"unknown expense category: {category!r}")
    description = require_text(description, what="expense description", max_len=200)
    submitted = submitted_on or date.today()
    if incurred_on > submitted:
        raise ValidationError("an expense cannot be claimed before it is incurred")
    if (submitted - incurred_on).days > CLAIM_WINDOW_DAYS:
        raise ValidationError(
            f"expense incurred {incurred_on.isoformat()} is more than"
            f" {CLAIM_WINDOW_DAYS} days before submission; too stale to audit"
        )
    receipt_ref = receipt_ref.strip()
    if category == "mileage":
        if amount_cents is not None:
            raise ValidationError("mileage is priced from miles, not an amount")
        if miles_x10 is None:
            raise ValidationError("a mileage claim needs --miles")
        require_int_range(miles_x10, what="miles (tenths)", low=1, high=5000)
        require_int_range(rate_cents_per_mile, what="rate per mile", low=1, high=200)
        amount = (miles_x10 * rate_cents_per_mile + 5) // 10
    else:
        if miles_x10 is not None:
            raise ValidationError("only mileage claims carry miles")
        if amount_cents is None:
            raise ValidationError(f"a {category} claim needs --amount")
        amount = require_int_range(
            amount_cents, what="expense amount", low=1, high=1_000_000
        )
        if category == "meals" and amount > MEALS_CAP_CENTS:
            raise ValidationError(
                f"meals are capped at {MEALS_CAP_CENTS} cents a claim;"
                f" {amount} is a banquet, not a duty lunch"
            )
    if (category in RECEIPT_CATEGORIES or amount > RECEIPT_THRESHOLD_CENTS) and (
        not receipt_ref
    ):
        raise ValidationError(
            f"a {category} claim of {amount} cents needs a receipt reference"
        )
    with store.write():
        person = get_person(store, person_ref)
        if person["status"] != "active":
            raise ConflictError(
                f"{person['code']} is {person['status']}; only active people"
                " can claim expenses"
            )
        if incurred_on.isoformat() < str(person["joined_on"]):
            raise ValidationError(
                f"expense predates {person['code']} joining on"
                f" {person['joined_on']}"
            )
        shift_id = None
        if shift_ref is not None:
            shift = get_shift(store, shift_ref)
            _check_shift_link(store, int(person["id"]), shift, incurred_on)
            shift_id = int(shift["id"])
        duplicate = store.one(
            "SELECT code FROM expense_claims WHERE person_id = ?"
            " AND category = ? AND incurred_on = ? AND amount_cents = ?"
            " AND status IN ('submitted', 'approved', 'paid')",
            (person["id"], category, incurred_on.isoformat(), amount),
        )
        if duplicate is not None:
            raise ConflictError(
                f"looks like a duplicate of {duplicate['code']}: same person,"
                " category, day and amount already live"
            )
        month_total = _month_live_total(store, int(person["id"]), incurred_on)
        if month_total + amount > MONTHLY_CAP_CENTS:
            raise ConflictError(
                f"{person['code']} already has {month_total} cents of live"
                f" claims incurred in {incurred_on.isoformat()[:7]}; the"
                f" monthly cap is {MONTHLY_CAP_CENTS} cents"
            )
        code = next_code(store, "expense_claims", "EXP")
        try:
            claim_id = store.execute(
                "INSERT INTO expense_claims (code, person_id, shift_id,"
                " category, description, incurred_on, submitted_on,"
                " miles_x10, rate_cents_per_mile, amount_cents,"
                " receipt_ref, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    person["id"],
                    shift_id,
                    category,
                    description,
                    incurred_on.isoformat(),
                    submitted.isoformat(),
                    miles_x10 if category == "mileage" else None,
                    rate_cents_per_mile if category == "mileage" else None,
                    amount,
                    receipt_ref,
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(f"expense claim {code} already exists") from exc
        store.audit(
            actor,
            "expense.submit",
            "expense_claim",
            claim_id,
            {"code": code, "category": category, "amount_cents": amount},
        )
        return _view(store, get_claim(store, claim_id))


def _decide_guard(actor: str, claim: dict[str, Any], person: dict[str, Any]) -> None:
    names = {str(person["code"]).lower(), str(person["name"]).lower()}
    if actor.strip().lower() in names:
        raise ConflictError(
            "the claimant cannot decide their own claim;"
            " approval needs a second pair of eyes"
        )


def approve_claim(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    approved_cents: int | None = None,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    decided = on or date.today()
    with store.write():
        claim = get_claim(store, ref)
        check_transition("expense claim", claim["status"], "approved", TRANSITIONS)
        person = get_person(store, int(claim["person_id"]))
        _decide_guard(actor, claim, person)
        if decided.isoformat() < str(claim["submitted_on"]):
            raise ValidationError("a claim cannot be decided before it is submitted")
        amount = (
            int(claim["amount_cents"]) if approved_cents is None else approved_cents
        )
        require_int_range(amount, what="approved amount", low=1, high=1_000_000)
        if amount > int(claim["amount_cents"]):
            raise ValidationError(
                "approval may cut a claim but never raise it above"
                f" {claim['amount_cents']} cents"
            )
        reason = reason.strip()
        if amount < int(claim["amount_cents"]) and not reason:
            raise ValidationError(
                "cutting a claim needs a reason the claimant can read"
            )
        store.execute(
            "UPDATE expense_claims SET status = 'approved', approved_cents = ?,"
            " decided_on = ?, decided_by = ?, decision_reason = ? WHERE id = ?",
            (amount, decided.isoformat(), actor, reason, claim["id"]),
        )
        store.audit(
            actor,
            "expense.approve",
            "expense_claim",
            int(claim["id"]),
            {"approved_cents": amount},
        )
        return _view(store, get_claim(store, int(claim["id"])))


def reject_claim(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="rejection reason", max_len=300)
    decided = on or date.today()
    with store.write():
        claim = get_claim(store, ref)
        check_transition("expense claim", claim["status"], "rejected", TRANSITIONS)
        person = get_person(store, int(claim["person_id"]))
        _decide_guard(actor, claim, person)
        if decided.isoformat() < str(claim["submitted_on"]):
            raise ValidationError("a claim cannot be decided before it is submitted")
        store.execute(
            "UPDATE expense_claims SET status = 'rejected', decided_on = ?,"
            " decided_by = ?, decision_reason = ? WHERE id = ?",
            (decided.isoformat(), actor, reason, claim["id"]),
        )
        store.audit(
            actor,
            "expense.reject",
            "expense_claim",
            int(claim["id"]),
            {"reason": reason},
        )
        return _view(store, get_claim(store, int(claim["id"])))


def pay_claim(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    method: str = "bank",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if method not in PAY_METHODS:
        raise ValidationError(f"unknown payment method: {method!r}")
    paid = on or date.today()
    with store.write():
        claim = get_claim(store, ref)
        check_transition("expense claim", claim["status"], "paid", TRANSITIONS)
        if paid.isoformat() < str(claim["decided_on"]):
            raise ValidationError("a claim cannot be paid before it is approved")
        store.execute(
            "UPDATE expense_claims SET status = 'paid', paid_on = ?,"
            " paid_method = ? WHERE id = ?",
            (paid.isoformat(), method, claim["id"]),
        )
        store.audit(
            actor,
            "expense.pay",
            "expense_claim",
            int(claim["id"]),
            {"method": method, "amount_cents": claim["approved_cents"]},
        )
        return _view(store, get_claim(store, int(claim["id"])))


def withdraw_claim(store: Store, actor: str | None, ref: str | int) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        claim = get_claim(store, ref)
        check_transition("expense claim", claim["status"], "withdrawn", TRANSITIONS)
        store.execute(
            "UPDATE expense_claims SET status = 'withdrawn' WHERE id = ?",
            (claim["id"],),
        )
        store.audit(actor, "expense.withdraw", "expense_claim", int(claim["id"]), {})
        return _view(store, get_claim(store, int(claim["id"])))


def list_claims(
    store: Store,
    *,
    status: str | None = None,
    person_ref: str | int | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"unknown expense status: {status!r}")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if person_ref is not None:
        clauses.append("person_id = ?")
        params.append(get_person(store, person_ref)["id"])
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM expense_claims{where} ORDER BY incurred_on, id",  # noqa: S608
        tuple(params),
    )
    return [_view(store, row) for row in rows]


def show_claim(store: Store, ref: str | int) -> dict[str, Any]:
    return _view(store, get_claim(store, ref))


def expense_due(store: Store, *, on: date) -> dict[str, Any]:
    """The treasurer's chase list: stale decisions and stale payments."""
    decision_cutoff = (on - timedelta(days=DECISION_DUE_DAYS)).isoformat()
    payment_cutoff = (on - timedelta(days=PAYMENT_DUE_DAYS)).isoformat()
    decisions = store.all(
        "SELECT * FROM expense_claims WHERE status = 'submitted'"
        " AND submitted_on <= ? ORDER BY submitted_on, id",
        (decision_cutoff,),
    )
    payments = store.all(
        "SELECT * FROM expense_claims WHERE status = 'approved'"
        " AND decided_on <= ? ORDER BY decided_on, id",
        (payment_cutoff,),
    )
    return {
        "on": on.isoformat(),
        "decisions_owed": [
            {
                **_view(store, row),
                "waiting_days": (
                    on - date.fromisoformat(str(row["submitted_on"]))
                ).days,
            }
            for row in decisions
        ],
        "payments_owed": [
            {
                **_view(store, row),
                "waiting_days": (on - date.fromisoformat(str(row["decided_on"]))).days,
            }
            for row in payments
        ],
        "payments_owed_cents": sum(int(r["approved_cents"]) for r in payments),
    }


def expense_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT * FROM expense_claims WHERE incurred_on BETWEEN ? AND ?"
        " ORDER BY incurred_on, id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_category: dict[str, dict[str, Any]] = {}
    for row in rows:
        bucket = by_category.setdefault(
            str(row["category"]),
            {
                "category": row["category"],
                "claims": 0,
                "claimed_cents": 0,
                "approved_cents": 0,
                "paid_cents": 0,
            },
        )
        bucket["claims"] += 1
        if row["status"] not in ("rejected", "withdrawn"):
            bucket["claimed_cents"] += int(row["amount_cents"])
        if row["approved_cents"] is not None:
            bucket["approved_cents"] += int(row["approved_cents"])
        if row["status"] == "paid":
            bucket["paid_cents"] += int(row["approved_cents"])
    decided = [r for r in rows if r["status"] in ("approved", "rejected", "paid")]
    rejected = [r for r in rows if r["status"] == "rejected"]
    paid = [r for r in rows if r["status"] == "paid"]
    decision_days = [
        (
            date.fromisoformat(str(r["decided_on"]))
            - date.fromisoformat(str(r["submitted_on"]))
        ).days
        for r in decided
    ]
    payment_days = [
        (
            date.fromisoformat(str(r["paid_on"]))
            - date.fromisoformat(str(r["decided_on"]))
        ).days
        for r in paid
    ]
    claimants = {int(r["person_id"]) for r in rows if r["status"] == "paid"}
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "claims": len(rows),
        "by_category": [by_category[k] for k in CATEGORIES if k in by_category],
        "claimed_cents": sum(b["claimed_cents"] for b in by_category.values()),
        "approved_cents": sum(b["approved_cents"] for b in by_category.values()),
        "paid_cents": sum(b["paid_cents"] for b in by_category.values()),
        "outstanding_cents": sum(
            int(r["approved_cents"]) for r in rows if r["status"] == "approved"
        ),
        "rejection_rate_percent": (
            round(100.0 * len(rejected) / len(decided), 1) if decided else 0.0
        ),
        "average_decision_days": (
            round(sum(decision_days) / len(decision_days), 1) if decision_days else 0.0
        ),
        "average_payment_days": (
            round(sum(payment_days) / len(payment_days), 1) if payment_days else 0.0
        ),
        "people_repaid": len(claimants),
    }
