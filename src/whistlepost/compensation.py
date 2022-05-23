"""Delay compensation: what a late or cancelled train owes its passengers.

A claim hangs off a ticket booking and the actual running recorded for
its service, so the timetable, the record of the day and the money can
never disagree. The policy is the usual delay-repay ladder, measured
on arrival delay: 30-59 minutes back a quarter of the fare, 60-119
half, two hours or more the whole fare. A cancelled train, or one
part-cancelled short of its destination, owes the whole fare too —
the passenger never arrived.

The basis is what the passenger actually stands to lose: the booking
total less any refund already given, so compensation never pays twice
for the same money. Only paid or checked-in bookings can claim (an
unpaid reservation lost nothing; a cancelled booking takes the refund
route instead). Claims must arrive within 28 days of travel, and a
booking carries at most one live claim — a rejected claim may be
re-submitted with better evidence, a paid one may not.

Submission snapshots the outcome, delay, percentage and amount.
Approval re-derives them from the current actual and refund, because
an actual can be amended after a claim lands: if the train turns out
to have run to time, approval is refused and the claim must be
rejected with a reason instead. Payment records method and date.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
    conflict_or_validation,
)
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .tickets import get_booking
from .trains import get_service
from .values import format_money, normalize_code, require_text

CLAIM_STATUSES = ("submitted", "approved", "rejected", "paid")
PAYMENT_METHODS = ("cash", "card", "bank", "voucher")
CLAIM_WINDOW_DAYS = 28
DECISION_SLA_DAYS = 14
# (minimum arrival delay in minutes, percent of the basis repaid),
# strictest first.
DELAY_TIERS: tuple[tuple[int, int], ...] = ((120, 100), (60, 50), (30, 25))
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "submitted": ("approved", "rejected"),
    "approved": ("paid",),
    "rejected": (),
    "paid": (),
}


def percent_for_delay(delay_min: int) -> int:
    """Policy percentage for an arrival delay; 0 below the first tier."""
    for threshold, percent in DELAY_TIERS:
        if delay_min >= threshold:
            return percent
    return 0


def amount_for(basis_cents: int, percent: int) -> int:
    """Percentage of a basis in cents, rounded half up."""
    return (basis_cents * percent + 50) // 100


def get_claim(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "compensation_claims",
        "code",
        ref,
        normalize=lambda v: normalize_code(v, what="claim code"),
    )
    if row is None:
        raise NotFoundError(f"no such compensation claim: {ref!r}")
    return row


def _assess(store: Store, booking: dict[str, Any], on: date) -> dict[str, Any]:
    """Eligibility of one booking, with every problem named.

    Shared by the read-only ``check`` and by submission/approval, so
    the preview a passenger is quoted is the decision they get.
    """
    service = get_service(store, int(booking["service_id"]))
    service_date = date.fromisoformat(service["service_date"])
    actual = store.one(
        "SELECT * FROM service_actuals WHERE service_id = ?", (service["id"],)
    )
    problems: list[str] = []
    if booking["status"] == "reserved":
        problems.append("booking is unpaid; there is no fare to repay")
    elif booking["status"] == "cancelled":
        problems.append("booking was cancelled; use the refund route")
    basis = int(booking["total_cents"]) - int(booking["refund_cents"])
    if basis <= 0:
        problems.append("the fare has already been refunded in full")
    if on < service_date:
        problems.append(
            f"service {service['code']} runs {service['service_date']};"
            " a claim cannot precede travel"
        )
    deadline = service_date + timedelta(days=CLAIM_WINDOW_DAYS)
    if on > deadline:
        problems.append(
            f"claim window closed {deadline.isoformat()}"
            f" ({CLAIM_WINDOW_DAYS} days after travel)"
        )
    outcome: str | None = None
    delay_min: int | None = None
    percent = 0
    if actual is None:
        problems.append(
            f"no actual running recorded for {service['code']}"
            f" on {service['service_date']} yet"
        )
    else:
        outcome = str(actual["outcome"])
        if outcome == "ran":
            delay_min = max(
                0, int(actual["actual_arrive_min"]) - int(service["arrive_min"])
            )
            percent = percent_for_delay(delay_min)
            if percent == 0:
                problems.append(
                    f"arrived {delay_min} minutes late; compensation"
                    " starts at 30 minutes"
                )
        else:
            percent = 100
    live = store.one(
        "SELECT code, status FROM compensation_claims"
        " WHERE booking_id = ? AND status <> 'rejected'",
        (booking["id"],),
    )
    if live is not None:
        problems.append(f"booking already has claim {live['code']} ({live['status']})")
    return {
        "booking": booking["reference"],
        "service": service["code"],
        "service_date": service["service_date"],
        "outcome": outcome,
        "delay_min": delay_min,
        "percent": percent,
        "basis_cents": max(basis, 0),
        "amount_cents": amount_for(max(basis, 0), percent),
        "claim_deadline": deadline.isoformat(),
        "eligible": not problems,
        "problems": problems,
    }


def check_booking(
    store: Store, booking_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Quote what a booking could claim today, without writing."""
    on = on or date.today()
    return _assess(store, get_booking(store, booking_ref), on)


def _claim_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    booking = get_booking(store, int(row["booking_id"]))
    service = get_service(store, int(booking["service_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "booking": booking["reference"],
        "service": service["code"],
        "service_date": service["service_date"],
        "claimant_name": row["claimant_name"],
        "contact": row["contact"] or None,
        "submitted_on": row["submitted_on"],
        "outcome": row["outcome"],
        "delay_min": row["delay_min"],
        "percent": row["percent"],
        "basis_cents": row["basis_cents"],
        "amount_cents": row["amount_cents"],
        "amount": format_money(int(row["amount_cents"])),
        "status": row["status"],
        "decided_on": row["decided_on"],
        "decided_by": row["decided_by"] or None,
        "rejection_reason": row["rejection_reason"] or None,
        "paid_on": row["paid_on"],
        "payment_method": row["payment_method"] or None,
    }


def submit_claim(
    store: Store,
    actor: str | None,
    booking_ref: str | int,
    *,
    claimant_name: str | None = None,
    contact: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        booking = get_booking(store, booking_ref)
        assessed = _assess(store, booking, on)
        if not assessed["eligible"]:
            raise ConflictError(
                "booking cannot claim: " + "; ".join(assessed["problems"])
            )
        claimant = require_text(
            claimant_name or str(booking["customer_name"]),
            what="claimant name",
            max_len=120,
        )
        code = next_code(store, "compensation_claims", "CLM")
        try:
            claim_id = store.execute(
                "INSERT INTO compensation_claims (code, booking_id,"
                " claimant_name, contact, submitted_on, outcome,"
                " delay_min, percent, basis_cents, amount_cents,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    booking["id"],
                    claimant,
                    contact.strip() or str(booking["contact"]),
                    on.isoformat(),
                    assessed["outcome"],
                    assessed["delay_min"],
                    assessed["percent"],
                    assessed["basis_cents"],
                    assessed["amount_cents"],
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"booking {booking['reference']} already has a live claim"
            ) from exc
        store.audit(
            actor,
            "compensation.submit",
            "compensation_claim",
            claim_id,
            {
                "code": code,
                "booking": booking["reference"],
                "amount_cents": assessed["amount_cents"],
            },
        )
        return _claim_view(store, get_claim(store, claim_id))


def list_claims(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in CLAIM_STATUSES:
        raise ValidationError(f"unknown claim status: {status!r}")
    sql = "SELECT * FROM compensation_claims"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY submitted_on, code"
    return [_claim_view(store, row) for row in store.all(sql, params)]


def show_claim(store: Store, ref: str | int) -> dict[str, Any]:
    return _claim_view(store, get_claim(store, ref))


def approve_claim(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Approve, re-deriving the amount from the current actual.

    The submitted snapshot can be stale — an actual amended since, or
    a refund given in the meantime — so approval settles on today's
    facts, and refuses outright if nothing is owed any more.
    """
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_claim(store, ref)
        check_transition("claim", row["status"], "approved", _TRANSITIONS)
        if on < date.fromisoformat(row["submitted_on"]):
            raise ValidationError("approval cannot precede submission")
        booking = get_booking(store, int(row["booking_id"]))
        # Re-assess as of submission: the window was met then, and a
        # slow decision must not void a timely claim. The live-claim
        # problem is this claim itself, so it is filtered out.
        assessed = _assess(store, booking, date.fromisoformat(row["submitted_on"]))
        problems = [p for p in assessed["problems"] if "already has claim" not in p]
        if problems or assessed["percent"] == 0:
            raise ConflictError(
                f"claim {row['code']} is no longer payable: "
                + "; ".join(problems or ["nothing is owed"])
                + "; reject it with a reason"
            )
        store.execute(
            "UPDATE compensation_claims SET status = 'approved',"
            " outcome = ?, delay_min = ?, percent = ?, basis_cents = ?,"
            " amount_cents = ?, decided_on = ?, decided_by = ?"
            " WHERE id = ?",
            (
                assessed["outcome"],
                assessed["delay_min"],
                assessed["percent"],
                assessed["basis_cents"],
                assessed["amount_cents"],
                on.isoformat(),
                actor,
                row["id"],
            ),
        )
        store.audit(
            actor,
            "compensation.approve",
            "compensation_claim",
            int(row["id"]),
            {"code": row["code"], "amount_cents": assessed["amount_cents"]},
        )
        return _claim_view(store, get_claim(store, int(row["id"])))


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
    on = on or date.today()
    with store.write():
        row = get_claim(store, ref)
        check_transition("claim", row["status"], "rejected", _TRANSITIONS)
        if on < date.fromisoformat(row["submitted_on"]):
            raise ValidationError("rejection cannot precede submission")
        store.execute(
            "UPDATE compensation_claims SET status = 'rejected',"
            " decided_on = ?, decided_by = ?, rejection_reason = ?"
            " WHERE id = ?",
            (on.isoformat(), actor, reason, row["id"]),
        )
        store.audit(
            actor,
            "compensation.reject",
            "compensation_claim",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _claim_view(store, get_claim(store, int(row["id"])))


def pay_claim(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    method: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if method not in PAYMENT_METHODS:
        raise ValidationError(f"payment method must be one of {PAYMENT_METHODS}")
    on = on or date.today()
    with store.write():
        row = get_claim(store, ref)
        check_transition("claim", row["status"], "paid", _TRANSITIONS)
        if on < date.fromisoformat(row["decided_on"]):
            raise ValidationError("payment cannot precede approval")
        store.execute(
            "UPDATE compensation_claims SET status = 'paid', paid_on = ?,"
            " payment_method = ? WHERE id = ?",
            (on.isoformat(), method, row["id"]),
        )
        store.audit(
            actor,
            "compensation.pay",
            "compensation_claim",
            int(row["id"]),
            {
                "code": row["code"],
                "method": method,
                "amount_cents": row["amount_cents"],
            },
        )
        return _claim_view(store, get_claim(store, int(row["id"])))


def decision_due(store: Store, *, on: date | None = None) -> dict[str, Any]:
    """Submitted claims past the decision SLA: the chase list."""
    on = on or date.today()
    rows = store.all(
        "SELECT * FROM compensation_claims WHERE status = 'submitted'"
        " ORDER BY submitted_on, code"
    )
    due = []
    for row in rows:
        waited = (on - date.fromisoformat(row["submitted_on"])).days
        if waited > DECISION_SLA_DAYS:
            view = _claim_view(store, row)
            view["waiting_days"] = waited
            due.append(view)
    return {"on": on.isoformat(), "sla_days": DECISION_SLA_DAYS, "due": due}


def compensation_report(
    store: Store, *, from_date: date, to_date: date
) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end precedes its start")
    rows = store.all(
        "SELECT * FROM compensation_claims"
        " WHERE submitted_on BETWEEN ? AND ? ORDER BY submitted_on, code",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_status: dict[str, dict[str, int]] = {
        status: {"claims": 0, "amount_cents": 0} for status in CLAIM_STATUSES
    }
    by_outcome: dict[str, int] = {}
    delays: list[int] = []
    decided = 0
    approved = 0
    for row in rows:
        bucket = by_status[row["status"]]
        bucket["claims"] += 1
        bucket["amount_cents"] += int(row["amount_cents"])
        by_outcome[row["outcome"]] = by_outcome.get(row["outcome"], 0) + 1
        if row["delay_min"] is not None:
            delays.append(int(row["delay_min"]))
        if row["status"] in ("approved", "rejected", "paid"):
            decided += 1
        if row["status"] in ("approved", "paid"):
            approved += 1
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "claims": len(rows),
        "by_status": [
            {"status": status, **by_status[status]} for status in CLAIM_STATUSES
        ],
        "by_outcome": [
            {"outcome": outcome, "claims": count}
            for outcome, count in sorted(by_outcome.items())
        ],
        "paid_cents": by_status["paid"]["amount_cents"],
        "outstanding_cents": by_status["submitted"]["amount_cents"]
        + by_status["approved"]["amount_cents"],
        "approval_rate_percent": (
            round(100 * approved / decided, 1) if decided else None
        ),
        "average_delay_min": (round(sum(delays) / len(delays), 1) if delays else None),
    }
