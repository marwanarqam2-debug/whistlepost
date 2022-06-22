"""Revenue protection: fare inspections and penalty fare notices.

An inspection is a ticket inspector — an active person holding the
ticket-inspector competency on the day — checking a passenger service
and recording how many passengers were checked. A penalty notice
hangs off an inspection, so every notice traces to a train, a date
and an inspector with papers in order, and an inspection cannot
produce more notices than passengers checked.

The penalty is the greater of a flat minimum and twice the fare that
should have been bought, snapshotted from that fare at issue. Paid
within 21 days it halves. An appeal within the same 21 days freezes
the clock: if the appeal is rejected, the early-payment deadline is
extended by the days the appeal took, so appealing never costs the
passenger the discount. An accepted appeal cancels the notice.
Unpaid 42 days after issue (or after a rejected appeal) a notice may
be escalated, adding an administration fee; from there it is paid in
full or written off with a reason. Payment is exact — the amount due
on the day, no more, no less — so the ledger always states what was
owed and what was taken.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import (
    ConflictError,
    FitnessError,
    NotFoundError,
    ValidationError,
    conflict_or_validation,
)
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .tickets import get_fare
from .trains import get_service
from .values import format_money, normalize_code, require_int_range, require_text

REASONS = (
    "no_ticket",
    "wrong_ticket",
    "expired_ticket",
    "no_railcard",
    "over_travel",
    "other",
)
NOTICE_STATUSES = (
    "issued",
    "appealed",
    "upheld",
    "cancelled",
    "paid",
    "escalated",
    "written_off",
)
PAYMENT_METHODS = ("cash", "card", "bank")
MIN_PENALTY_CENTS = 5000
EARLY_DAYS = 21
APPEAL_DAYS = 21
ESCALATE_AFTER_DAYS = 42
ADMIN_FEE_CENTS = 2500
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "issued": ("appealed", "paid", "escalated"),
    "appealed": ("upheld", "cancelled"),
    "upheld": ("paid", "escalated"),
    "cancelled": (),
    "paid": (),
    "escalated": ("paid", "written_off"),
    "written_off": (),
}


def penalty_for_fare(fare_cents: int) -> int:
    """Flat minimum or twice the fare, whichever is greater."""
    return max(MIN_PENALTY_CENTS, 2 * fare_cents)


def get_inspection(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "fare_inspections",
        "code",
        ref,
        normalize=lambda v: normalize_code(v, what="inspection code"),
    )
    if row is None:
        raise NotFoundError(f"no such fare inspection: {ref!r}")
    return row


def get_notice(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "penalty_notices",
        "code",
        ref,
        normalize=lambda v: normalize_code(v, what="penalty notice code"),
    )
    if row is None:
        raise NotFoundError(f"no such penalty notice: {ref!r}")
    return row


def _early_deadline(row: dict[str, Any]) -> date:
    """21 days from issue, extended by any appeal's duration."""
    deadline = date.fromisoformat(row["issued_on"]) + timedelta(days=EARLY_DAYS)
    if row["appeal_on"] is not None and row["decided_on"] is not None:
        deadline += date.fromisoformat(row["decided_on"]) - date.fromisoformat(
            row["appeal_on"]
        )
    return deadline


def _escalation_date(row: dict[str, Any]) -> date:
    base = row["decided_on"] or row["issued_on"]
    return date.fromisoformat(base) + timedelta(days=ESCALATE_AFTER_DAYS)


def amount_due(row: dict[str, Any], on: date) -> int:
    """What paying this notice on ``on`` costs; 0 when nothing is owed."""
    if row["status"] in ("cancelled", "paid", "written_off"):
        return 0
    if row["status"] == "escalated":
        return int(row["penalty_cents"]) + int(row["admin_fee_cents"])
    if on <= _early_deadline(row):
        return int(row["penalty_cents"]) // 2
    return int(row["penalty_cents"])


def _inspection_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    service = get_service(store, int(row["service_id"]))
    notices = store.one(
        "SELECT COUNT(*) AS n FROM penalty_notices WHERE inspection_id = ?",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "service": service["code"],
        "service_date": service["service_date"],
        "inspector": get_person(store, int(row["inspector_id"]))["code"],
        "passengers_checked": row["passengers_checked"],
        "notices_issued": int(notices["n"]) if notices else 0,
        "notes": row["notes"] or None,
    }


def record_inspection(
    store: Store,
    actor: str | None,
    *,
    service_ref: str | int,
    inspector_ref: str | int,
    passengers_checked: int,
    service_on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(
        passengers_checked, what="passengers checked", low=0, high=100_000
    )
    with store.write():
        service = get_service(store, service_ref, on=service_on)
        if service["kind"] == "empty":
            raise FitnessError(
                f"service {service['code']} is empty stock; nobody to check"
            )
        if service["status"] == "cancelled":
            raise ConflictError(f"service {service['code']} was cancelled")
        inspector = get_person(store, inspector_ref)
        if inspector["status"] != "active":
            raise ConflictError(
                f"{inspector['code']} is {inspector['status']};"
                " only active inspectors check tickets"
            )
        competency = store.one(
            "SELECT * FROM competencies WHERE person_id = ?"
            " AND role = 'ticket_inspector'",
            (inspector["id"],),
        )
        if competency is None:
            raise FitnessError(
                f"{inspector['code']} holds no ticket_inspector competency"
            )
        if competency["expires_on"] < service["service_date"]:
            raise FitnessError(
                f"{inspector['code']}'s ticket_inspector competency expired"
                f" {competency['expires_on']}, before {service['service_date']}"
            )
        code = next_code(store, "fare_inspections", "INSP")
        try:
            inspection_id = store.execute(
                "INSERT INTO fare_inspections (code, service_id,"
                " inspector_id, passengers_checked, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    code,
                    service["id"],
                    inspector["id"],
                    passengers_checked,
                    notes.strip(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"inspection code already exists: {code}"
            ) from exc
        store.audit(
            actor,
            "penalty.inspect",
            "fare_inspection",
            inspection_id,
            {"code": code, "service": service["code"]},
        )
        return _inspection_view(store, get_inspection(store, inspection_id))


def list_inspections(store: Store) -> list[dict[str, Any]]:
    rows = store.all("SELECT * FROM fare_inspections ORDER BY code")
    return [_inspection_view(store, row) for row in rows]


def _notice_view(
    store: Store, row: dict[str, Any], on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    inspection = get_inspection(store, int(row["inspection_id"]))
    service = get_service(store, int(inspection["service_id"]))
    due = amount_due(row, on)
    return {
        "id": row["id"],
        "code": row["code"],
        "inspection": inspection["code"],
        "service": service["code"],
        "service_date": service["service_date"],
        "passenger_name": row["passenger_name"],
        "contact": row["contact"] or None,
        "reason": row["reason"],
        "fare": get_fare(store, int(row["fare_id"]))["code"],
        "fare_cents": row["fare_cents"],
        "penalty_cents": row["penalty_cents"],
        "early_amount_cents": int(row["penalty_cents"]) // 2,
        "early_deadline": _early_deadline(row).isoformat(),
        "issued_on": row["issued_on"],
        "status": row["status"],
        "amount_due_cents": due,
        "amount_due": format_money(due),
        "appeal_on": row["appeal_on"],
        "decided_on": row["decided_on"],
        "decision_reason": row["decision_reason"] or None,
        "paid_on": row["paid_on"],
        "paid_cents": row["paid_cents"],
        "payment_method": row["payment_method"] or None,
        "escalated_on": row["escalated_on"],
        "admin_fee_cents": row["admin_fee_cents"],
    }


def issue_notice(
    store: Store,
    actor: str | None,
    inspection_ref: str | int,
    *,
    passenger_name: str,
    reason: str,
    fare_ref: str | int,
    contact: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if reason not in REASONS:
        raise ValidationError(f"reason must be one of {REASONS}")
    passenger_name = require_text(passenger_name, what="passenger name", max_len=120)
    with store.write():
        inspection = get_inspection(store, inspection_ref)
        service = get_service(store, int(inspection["service_id"]))
        issued_on = on or date.fromisoformat(service["service_date"])
        if issued_on < date.fromisoformat(service["service_date"]):
            raise ValidationError(
                "a notice cannot be issued before the train ran"
                f" ({service['service_date']})"
            )
        existing = store.one(
            "SELECT COUNT(*) AS n FROM penalty_notices WHERE inspection_id = ?",
            (inspection["id"],),
        )
        if existing and int(existing["n"]) >= int(inspection["passengers_checked"]):
            raise ConflictError(
                f"inspection {inspection['code']} checked"
                f" {inspection['passengers_checked']} passengers and already"
                f" produced {existing['n']} notices"
            )
        fare = get_fare(store, fare_ref)
        fare_cents = int(fare["price_cents"])
        code = next_code(store, "penalty_notices", "PFN")
        try:
            notice_id = store.execute(
                "INSERT INTO penalty_notices (code, inspection_id,"
                " passenger_name, contact, reason, fare_id, fare_cents,"
                " penalty_cents, issued_on, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    inspection["id"],
                    passenger_name,
                    contact.strip(),
                    reason,
                    fare["id"],
                    fare_cents,
                    penalty_for_fare(fare_cents),
                    issued_on.isoformat(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"penalty notice code already exists: {code}"
            ) from exc
        store.audit(
            actor,
            "penalty.issue",
            "penalty_notice",
            notice_id,
            {
                "code": code,
                "reason": reason,
                "penalty_cents": penalty_for_fare(fare_cents),
            },
        )
        return _notice_view(store, get_notice(store, notice_id), issued_on)


def list_notices(
    store: Store, *, status: str | None = None, on: date | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in NOTICE_STATUSES:
        raise ValidationError(f"unknown notice status: {status!r}")
    sql = "SELECT * FROM penalty_notices"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY issued_on, code"
    return [_notice_view(store, row, on) for row in store.all(sql, params)]


def show_notice(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _notice_view(store, get_notice(store, ref), on)


def appeal_notice(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="appeal reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_notice(store, ref)
        check_transition("notice", row["status"], "appealed", _TRANSITIONS)
        deadline = date.fromisoformat(row["issued_on"]) + timedelta(days=APPEAL_DAYS)
        if on > deadline:
            raise ConflictError(
                f"appeal window closed {deadline.isoformat()}"
                f" ({APPEAL_DAYS} days after issue)"
            )
        if on < date.fromisoformat(row["issued_on"]):
            raise ValidationError("appeal cannot precede issue")
        store.execute(
            "UPDATE penalty_notices SET status = 'appealed', appeal_on = ?,"
            " appeal_reason = ? WHERE id = ?",
            (on.isoformat(), reason, row["id"]),
        )
        store.audit(
            actor,
            "penalty.appeal",
            "penalty_notice",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _notice_view(store, get_notice(store, int(row["id"])), on)


def decide_appeal(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    upheld: bool,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="decision reason", max_len=300)
    on = on or date.today()
    target = "upheld" if upheld else "cancelled"
    with store.write():
        row = get_notice(store, ref)
        check_transition("notice", row["status"], target, _TRANSITIONS)
        if on < date.fromisoformat(row["appeal_on"]):
            raise ValidationError("decision cannot precede the appeal")
        store.execute(
            "UPDATE penalty_notices SET status = ?, decided_on = ?,"
            " decision_reason = ? WHERE id = ?",
            (target, on.isoformat(), reason, row["id"]),
        )
        store.audit(
            actor,
            "penalty.decide",
            "penalty_notice",
            int(row["id"]),
            {"code": row["code"], "decision": target},
        )
        return _notice_view(store, get_notice(store, int(row["id"])), on)


def pay_notice(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    amount_cents: int,
    method: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if method not in PAYMENT_METHODS:
        raise ValidationError(f"payment method must be one of {PAYMENT_METHODS}")
    on = on or date.today()
    with store.write():
        row = get_notice(store, ref)
        check_transition("notice", row["status"], "paid", _TRANSITIONS)
        if on < date.fromisoformat(row["issued_on"]):
            raise ValidationError("payment cannot precede issue")
        due = amount_due(row, on)
        if amount_cents != due:
            raise ConflictError(
                f"notice {row['code']} owes {format_money(due)} on"
                f" {on.isoformat()}; payment must be exact"
            )
        store.execute(
            "UPDATE penalty_notices SET status = 'paid', paid_on = ?,"
            " paid_cents = ?, payment_method = ? WHERE id = ?",
            (on.isoformat(), amount_cents, method, row["id"]),
        )
        store.audit(
            actor,
            "penalty.pay",
            "penalty_notice",
            int(row["id"]),
            {"code": row["code"], "amount_cents": amount_cents, "method": method},
        )
        return _notice_view(store, get_notice(store, int(row["id"])), on)


def escalate_notice(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_notice(store, ref)
        check_transition("notice", row["status"], "escalated", _TRANSITIONS)
        earliest = _escalation_date(row)
        if on < earliest:
            raise ConflictError(
                f"notice {row['code']} cannot escalate before"
                f" {earliest.isoformat()} ({ESCALATE_AFTER_DAYS} days unpaid)"
            )
        store.execute(
            "UPDATE penalty_notices SET status = 'escalated',"
            " escalated_on = ?, admin_fee_cents = ? WHERE id = ?",
            (on.isoformat(), ADMIN_FEE_CENTS, row["id"]),
        )
        store.audit(
            actor,
            "penalty.escalate",
            "penalty_notice",
            int(row["id"]),
            {"code": row["code"], "admin_fee_cents": ADMIN_FEE_CENTS},
        )
        return _notice_view(store, get_notice(store, int(row["id"])), on)


def write_off_notice(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="write-off reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_notice(store, ref)
        check_transition("notice", row["status"], "written_off", _TRANSITIONS)
        store.execute(
            "UPDATE penalty_notices SET status = 'written_off',"
            " written_off_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        store.audit(
            actor,
            "penalty.write_off",
            "penalty_notice",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _notice_view(store, get_notice(store, int(row["id"])), on)


def overdue_notices(store: Store, *, on: date | None = None) -> dict[str, Any]:
    """Unpaid notices past the early window: the chase list."""
    on = on or date.today()
    rows = store.all(
        "SELECT * FROM penalty_notices"
        " WHERE status IN ('issued', 'upheld', 'escalated')"
        " ORDER BY issued_on, code"
    )
    overdue = []
    for row in rows:
        if on > _early_deadline(row):
            view = _notice_view(store, row, on)
            view["escalatable"] = row["status"] in (
                "issued",
                "upheld",
            ) and on >= _escalation_date(row)
            overdue.append(view)
    return {"on": on.isoformat(), "overdue": overdue}


def penalty_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end precedes its start")
    inspections = store.all(
        "SELECT i.* FROM fare_inspections i"
        " JOIN services s ON s.id = i.service_id"
        " WHERE s.service_date BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    rows = store.all(
        "SELECT * FROM penalty_notices WHERE issued_on BETWEEN ? AND ?"
        " ORDER BY issued_on, code",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_status: dict[str, int] = {status: 0 for status in NOTICE_STATUSES}
    by_reason: dict[str, int] = {}
    collected = 0
    outstanding = 0
    appeals = 0
    appeals_won = 0
    for row in rows:
        by_status[row["status"]] += 1
        by_reason[row["reason"]] = by_reason.get(row["reason"], 0) + 1
        collected += int(row["paid_cents"])
        outstanding += amount_due(row, to_date)
        if row["appeal_on"] is not None:
            appeals += 1
            if row["status"] == "cancelled":
                appeals_won += 1
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "inspections": len(inspections),
        "passengers_checked": sum(int(r["passengers_checked"]) for r in inspections),
        "notices": len(rows),
        "by_status": [
            {"status": status, "notices": by_status[status]}
            for status in NOTICE_STATUSES
        ],
        "by_reason": [
            {"reason": reason, "notices": count}
            for reason, count in sorted(by_reason.items())
        ],
        "collected_cents": collected,
        "outstanding_cents": outstanding,
        "appeals": appeals,
        "appeals_won": appeals_won,
    }
