"""Gift Aid declarations and reclaim claims.

The membership book only records a flag: this donor says tax may be
reclaimed.  Turning that into money needs the paperwork behind it.
A declaration names the donor (linked to a member where there is
one), carries the address a claim is audited against, is signed on
a date and may cover donations retrospectively -- up to four years
back, never into the future.  Cancelling a declaration stops cover
from the cancellation date; it cannot be backdated past a payment
already gathered into a claim, because that claim was made in good
faith on the declaration then in force.

A claim batch gathers every eligible, not-yet-claimed payment in
its period: donations flagged for Gift Aid and membership payments,
each covered by a declaration in force on the payment date.  The
reclaim is 25% of each payment, floored to whole cents per line so
the batch never claims a fraction of a cent it cannot evidence.
A payment can sit on one claim line ever (partial unique indexes),
so double-claiming is impossible even if gathering is retried;
rejecting a claim releases its lines for a corrected batch, and a
draft can be refreshed when a late declaration makes older payments
eligible.  Submitted claims are paid in full or in part -- never
more than claimed -- and the report keeps the outstanding eligible
total, the flagged-but-uncovered gap and what is awaiting payment
in front of the treasurer.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .errors import ConflictError, NotFoundError, ValidationError
from .membership import GIFT_AID_PERCENT, get_member
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso
from .values import (
    add_months,
    format_money,
    normalize_code,
    require_int_range,
    require_text,
)

DECLARATION_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("cancelled",),
    "cancelled": (),
}
CLAIM_STATUSES: dict[str, tuple[str, ...]] = {
    "draft": ("submitted", "rejected"),
    "submitted": ("paid", "rejected"),
    "paid": (),
    "rejected": (),
}
RETROSPECTIVE_MONTHS = 48


def reclaim_cents(amount_cents: int) -> int:
    """25% reclaim on one payment, floored to whole cents."""
    return amount_cents * GIFT_AID_PERCENT // 100


def get_declaration(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "gift_aid_declarations", "code", ref, normalize=normalize_code
    )
    if row is None:
        raise NotFoundError(f"no such Gift Aid declaration: {ref!r}")
    return row


def get_claim(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "gift_aid_claims", "code", ref, normalize=normalize_code
    )
    if row is None:
        raise NotFoundError(f"no such Gift Aid claim: {ref!r}")
    return row


def _member_code(store: Store, member_id: Any) -> str | None:
    if member_id is None:
        return None
    row = store.one("SELECT code FROM members WHERE id = ?", (member_id,))
    return str(row["code"]) if row else None


def _eligible_payments(
    store: Store,
    *,
    declaration_id: int | None = None,
    period_from: date | None = None,
    period_to: date | None = None,
) -> list[dict[str, Any]]:
    """Unclaimed payments covered by a declaration, oldest first.

    A donation must also carry its Gift Aid flag (the donor's intent
    for that gift); a membership payment needs only the declaration.
    Cover means the payment date falls inside the declaration window:
    on or after ``covers_from`` and before any cancellation date.
    """
    clauses = ["l.id IS NULL"]
    params: list[Any] = []
    if declaration_id is not None:
        clauses.append("d.id = ?")
        params.append(declaration_id)
    if period_from is not None:
        clauses.append("p.on_date >= ?")
        params.append(period_from.isoformat())
    if period_to is not None:
        clauses.append("p.on_date <= ?")
        params.append(period_to.isoformat())
    where = " AND ".join(clauses)
    donations_sql = (
        "SELECT 'donation' AS source_kind, p.id AS source_id,"  # noqa: S608
        " p.on_date AS on_date, p.amount_cents AS amount_cents,"
        " p.donor_name AS donor_name, d.id AS declaration_id,"
        " d.code AS declaration_code"
        " FROM donations p"
        " JOIN gift_aid_declarations d ON"
        "   (d.member_id IS NOT NULL AND d.member_id = p.member_id)"
        "   OR (d.member_id IS NULL AND p.member_id IS NULL"
        "       AND LOWER(d.donor_name) = LOWER(p.donor_name))"
        " LEFT JOIN gift_aid_claim_lines l ON l.donation_id = p.id"
        f" WHERE p.gift_aid = 1 AND p.amount_cents > 0 AND {where}"
        " AND p.on_date >= d.covers_from"
        " AND (d.cancelled_on IS NULL OR p.on_date < d.cancelled_on)"
        " ORDER BY p.on_date, p.id"
    )
    donations = store.all(donations_sql, tuple(params))
    payments_sql = (
        "SELECT 'member_payment' AS source_kind, p.id AS source_id,"  # noqa: S608
        " p.on_date AS on_date, p.amount_cents AS amount_cents,"
        " d.donor_name AS donor_name, d.id AS declaration_id,"
        " d.code AS declaration_code"
        " FROM member_payments p"
        " JOIN gift_aid_declarations d ON d.member_id = p.member_id"
        " LEFT JOIN gift_aid_claim_lines l"
        "   ON l.member_payment_id = p.id"
        f" WHERE p.amount_cents > 0 AND {where}"
        " AND p.on_date >= d.covers_from"
        " AND (d.cancelled_on IS NULL OR p.on_date < d.cancelled_on)"
        " ORDER BY p.on_date, p.id"
    )
    payments = store.all(payments_sql, tuple(params))
    rows = donations + payments
    rows.sort(
        key=lambda r: (str(r["on_date"]), str(r["source_kind"]), int(r["source_id"]))
    )
    return rows


def _declaration_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    eligible = _eligible_payments(store, declaration_id=int(row["id"]))
    claimed = store.one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS amount,"
        " COALESCE(SUM(reclaim_cents), 0) AS reclaim, COUNT(*) AS n"
        " FROM gift_aid_claim_lines WHERE declaration_id = ?",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "donor_name": row["donor_name"],
        "member": _member_code(store, row["member_id"]),
        "address": row["address"],
        "postcode": row["postcode"],
        "signed_on": row["signed_on"],
        "covers_from": row["covers_from"],
        "cancelled_on": row["cancelled_on"],
        "status": row["status"],
        "note": row["note"],
        "unclaimed_payments": len(eligible),
        "unclaimed_cents": sum(int(r["amount_cents"]) for r in eligible),
        "unclaimed_reclaim_cents": sum(
            reclaim_cents(int(r["amount_cents"])) for r in eligible
        ),
        "claimed_payments": int(claimed["n"]) if claimed else 0,
        "claimed_cents": int(claimed["amount"]) if claimed else 0,
        "claimed_reclaim_cents": int(claimed["reclaim"]) if claimed else 0,
    }


def create_declaration(
    store: Store,
    actor: str | None,
    *,
    donor_name: str = "",
    member_ref: str | int | None = None,
    address: str,
    postcode: str,
    signed_on: date | None = None,
    covers_from: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    address = require_text(address, what="donor address", max_len=200)
    postcode = require_text(postcode, what="postcode", max_len=16).upper()
    signed_on = signed_on or date.today()
    covers_from = covers_from or signed_on
    if covers_from > signed_on:
        raise ValidationError("a declaration cannot cover from after it is signed")
    if covers_from < add_months(signed_on, -RETROSPECTIVE_MONTHS):
        raise ValidationError(
            "a declaration reaches back at most four years from signing"
        )
    with store.write():
        member_id: int | None = None
        if member_ref is not None:
            member = get_member(store, member_ref)
            if member["status"] == "cancelled":
                raise ConflictError(f"member {member['code']} is cancelled")
            member_id = int(member["id"])
            donor_name = donor_name.strip() or str(member["name"])
            clash = store.one(
                "SELECT code FROM gift_aid_declarations"
                " WHERE member_id = ? AND status = 'active'",
                (member_id,),
            )
            if clash is not None:
                raise ConflictError(
                    f"member {member['code']} already has active"
                    f" declaration {clash['code']}"
                )
        donor_name = require_text(donor_name, what="donor name", max_len=120)
        if member_id is None:
            clash = store.one(
                "SELECT code FROM gift_aid_declarations"
                " WHERE member_id IS NULL AND status = 'active'"
                " AND LOWER(donor_name) = LOWER(?) AND postcode = ?",
                (donor_name, postcode),
            )
            if clash is not None:
                raise ConflictError(
                    f"{donor_name} already has active declaration {clash['code']}"
                )
        code = next_code(store, "gift_aid_declarations", "GAD")
        declaration_id = store.execute(
            "INSERT INTO gift_aid_declarations (code, member_id,"
            " donor_name, address, postcode, signed_on, covers_from,"
            " status, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                member_id,
                donor_name,
                address,
                postcode,
                signed_on.isoformat(),
                covers_from.isoformat(),
                note.strip()[:300],
                now_iso(),
            ),
        )
        if member_id is not None:
            # The declaration is the authority behind the member flag.
            store.execute("UPDATE members SET gift_aid = 1 WHERE id = ?", (member_id,))
        store.audit(
            actor,
            "gift_aid.declare",
            "gift_aid_declaration",
            declaration_id,
            {"code": code, "donor_name": donor_name},
        )
        return _declaration_view(store, get_declaration(store, declaration_id))


def cancel_declaration(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    on: date | None = None,
    reason: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_declaration(store, ref)
        check_transition(
            "declaration", str(row["status"]), "cancelled", DECLARATION_STATUSES
        )
        if on < date.fromisoformat(str(row["signed_on"])):
            raise ValidationError("a declaration cannot be cancelled before signing")
        gathered = store.one(
            "SELECT COUNT(*) AS n FROM gift_aid_claim_lines l"
            " JOIN gift_aid_claims c ON c.id = l.claim_id"
            " WHERE l.declaration_id = ? AND l.on_date >= ?"
            " AND c.status <> 'rejected'",
            (row["id"], on.isoformat()),
        )
        if gathered is not None and int(gathered["n"]):
            raise ConflictError(
                "payments on or after that date are already gathered"
                " into a claim; cancel from a later date"
            )
        store.execute(
            "UPDATE gift_aid_declarations SET status = 'cancelled',"
            " cancelled_on = ?, note = ? WHERE id = ?",
            (
                on.isoformat(),
                reason.strip()[:300] or row["note"],
                row["id"],
            ),
        )
        if row["member_id"] is not None:
            store.execute(
                "UPDATE members SET gift_aid = 0 WHERE id = ?",
                (row["member_id"],),
            )
        store.audit(
            actor,
            "gift_aid.cancel_declaration",
            "gift_aid_declaration",
            int(row["id"]),
            {"code": row["code"], "on": on.isoformat()},
        )
        return _declaration_view(store, get_declaration(store, int(row["id"])))


def list_declarations(
    store: Store, *, status: str | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in DECLARATION_STATUSES:
        raise ValidationError(
            f"status must be one of {', '.join(sorted(DECLARATION_STATUSES))}"
        )
    sql = "SELECT * FROM gift_aid_declarations WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY donor_name, code"
    return [_declaration_view(store, r) for r in store.all(sql, tuple(params))]


def show_declaration(store: Store, ref: str | int) -> dict[str, Any]:
    return _declaration_view(store, get_declaration(store, ref))


def _claim_lines(store: Store, claim_id: int) -> list[dict[str, Any]]:
    rows = store.all(
        "SELECT l.*, d.code AS declaration_code, d.donor_name AS donor_name"
        " FROM gift_aid_claim_lines l"
        " JOIN gift_aid_declarations d ON d.id = l.declaration_id"
        " WHERE l.claim_id = ? ORDER BY l.on_date, l.id",
        (claim_id,),
    )
    return [
        {
            "id": r["id"],
            "declaration": r["declaration_code"],
            "donor_name": r["donor_name"],
            "source_kind": r["source_kind"],
            "source_id": r["donation_id"] or r["member_payment_id"],
            "on_date": r["on_date"],
            "amount_cents": r["amount_cents"],
            "reclaim_cents": r["reclaim_cents"],
        }
        for r in rows
    ]


def _claim_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    lines = _claim_lines(store, int(row["id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "period_from": row["period_from"],
        "period_to": row["period_to"],
        "status": row["status"],
        "payments": len(lines),
        "eligible_cents": row["eligible_cents"],
        "eligible": format_money(int(row["eligible_cents"])),
        "reclaim_cents": row["reclaim_cents"],
        "reclaim": format_money(int(row["reclaim_cents"])),
        "submitted_on": row["submitted_on"],
        "paid_on": row["paid_on"],
        "paid_cents": row["paid_cents"],
        "shortfall_cents": (
            int(row["reclaim_cents"]) - int(row["paid_cents"])
            if row["paid_cents"] is not None
            else None
        ),
        "reference": row["reference"],
        "note": row["note"],
        "lines": lines,
    }


def _gather(store: Store, claim: dict[str, Any]) -> int:
    """Add every eligible unclaimed payment in the claim period."""
    rows = _eligible_payments(
        store,
        period_from=date.fromisoformat(str(claim["period_from"])),
        period_to=date.fromisoformat(str(claim["period_to"])),
    )
    for row in rows:
        amount = int(row["amount_cents"])
        store.execute(
            "INSERT INTO gift_aid_claim_lines (claim_id, declaration_id,"
            " source_kind, donation_id, member_payment_id, on_date,"
            " amount_cents, reclaim_cents, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                claim["id"],
                row["declaration_id"],
                row["source_kind"],
                row["source_id"] if row["source_kind"] == "donation" else None,
                row["source_id"] if row["source_kind"] == "member_payment" else None,
                row["on_date"],
                amount,
                reclaim_cents(amount),
                now_iso(),
            ),
        )
    _retotal(store, int(claim["id"]))
    return len(rows)


def _retotal(store: Store, claim_id: int) -> None:
    totals = store.one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS amount,"
        " COALESCE(SUM(reclaim_cents), 0) AS reclaim"
        " FROM gift_aid_claim_lines WHERE claim_id = ?",
        (claim_id,),
    )
    store.execute(
        "UPDATE gift_aid_claims SET eligible_cents = ?, reclaim_cents = ?"
        " WHERE id = ?",
        (
            int(totals["amount"]) if totals else 0,
            int(totals["reclaim"]) if totals else 0,
            claim_id,
        ),
    )


def create_claim(
    store: Store,
    actor: str | None,
    *,
    period_from: date,
    period_to: date,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if period_to < period_from:
        raise ValidationError("the claim period ends before it starts")
    if (period_to - period_from).days > 731:
        raise ValidationError("a claim period is at most two years")
    with store.write():
        overlap = store.one(
            "SELECT code FROM gift_aid_claims WHERE status <> 'rejected'"
            " AND period_from <= ? AND period_to >= ?",
            (period_to.isoformat(), period_from.isoformat()),
        )
        if overlap is not None:
            raise ConflictError(f"claim {overlap['code']} already covers that period")
        code = next_code(store, "gift_aid_claims", "GAC")
        claim_id = store.execute(
            "INSERT INTO gift_aid_claims (code, period_from, period_to,"
            " status, eligible_cents, reclaim_cents, created_at)"
            " VALUES (?, ?, ?, 'draft', 0, 0, ?)",
            (code, period_from.isoformat(), period_to.isoformat(), now_iso()),
        )
        gathered = _gather(store, get_claim(store, claim_id))
        if not gathered:
            raise ConflictError("no eligible unclaimed payments fall in that period")
        store.audit(
            actor,
            "gift_aid.claim_create",
            "gift_aid_claim",
            claim_id,
            {"code": code, "payments": gathered},
        )
        return _claim_view(store, get_claim(store, claim_id))


def refresh_claim(store: Store, actor: str | None, ref: str | int) -> dict[str, Any]:
    """Gather payments a late declaration made eligible into a draft."""
    actor = require_actor(actor)
    with store.write():
        claim = get_claim(store, ref)
        if claim["status"] != "draft":
            raise ConflictError(
                f"claim {claim['code']} is {claim['status']};"
                " only a draft can be refreshed"
            )
        gathered = _gather(store, claim)
        store.audit(
            actor,
            "gift_aid.claim_refresh",
            "gift_aid_claim",
            int(claim["id"]),
            {"code": claim["code"], "added": gathered},
        )
        view = _claim_view(store, get_claim(store, int(claim["id"])))
        view["added"] = gathered
        return view


def remove_line(
    store: Store, actor: str | None, ref: str | int, line_id: int, *, reason: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="removal reason", max_len=300)
    with store.write():
        claim = get_claim(store, ref)
        if claim["status"] != "draft":
            raise ConflictError(
                f"claim {claim['code']} is {claim['status']};"
                " lines come off a draft only"
            )
        line = store.one(
            "SELECT id FROM gift_aid_claim_lines WHERE id = ? AND claim_id = ?",
            (line_id, claim["id"]),
        )
        if line is None:
            raise NotFoundError(f"no line {line_id} on claim {claim['code']}")
        store.execute("DELETE FROM gift_aid_claim_lines WHERE id = ?", (line_id,))
        _retotal(store, int(claim["id"]))
        store.audit(
            actor,
            "gift_aid.claim_remove_line",
            "gift_aid_claim",
            int(claim["id"]),
            {"code": claim["code"], "line_id": line_id, "reason": reason},
        )
        return _claim_view(store, get_claim(store, int(claim["id"])))


def submit_claim(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    on: date | None = None,
    reference: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        claim = get_claim(store, ref)
        check_transition("claim", str(claim["status"]), "submitted", CLAIM_STATUSES)
        if on < date.fromisoformat(str(claim["period_to"])):
            raise ValidationError("a claim cannot be submitted before its period ends")
        if not _claim_lines(store, int(claim["id"])):
            raise ConflictError("an empty claim cannot be submitted")
        store.execute(
            "UPDATE gift_aid_claims SET status = 'submitted',"
            " submitted_on = ?, reference = ? WHERE id = ?",
            (on.isoformat(), reference.strip()[:80], claim["id"]),
        )
        store.audit(
            actor,
            "gift_aid.claim_submit",
            "gift_aid_claim",
            int(claim["id"]),
            {"code": claim["code"], "reclaim_cents": claim["reclaim_cents"]},
        )
        return _claim_view(store, get_claim(store, int(claim["id"])))


def pay_claim(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    paid_cents: int | None = None,
    on: date | None = None,
    reference: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if paid_cents is not None:
        require_int_range(paid_cents, what="paid amount", low=1, high=10**12)
    with store.write():
        claim = get_claim(store, ref)
        check_transition("claim", str(claim["status"]), "paid", CLAIM_STATUSES)
        if on < date.fromisoformat(str(claim["submitted_on"])):
            raise ValidationError("a claim cannot be paid before it was submitted")
        paid = int(claim["reclaim_cents"]) if paid_cents is None else paid_cents
        if paid > int(claim["reclaim_cents"]):
            raise ConflictError("a claim cannot be paid more than it claimed")
        store.execute(
            "UPDATE gift_aid_claims SET status = 'paid', paid_on = ?,"
            " paid_cents = ?, reference = ? WHERE id = ?",
            (
                on.isoformat(),
                paid,
                reference.strip()[:80] or claim["reference"],
                claim["id"],
            ),
        )
        store.audit(
            actor,
            "gift_aid.claim_pay",
            "gift_aid_claim",
            int(claim["id"]),
            {"code": claim["code"], "paid_cents": paid},
        )
        return _claim_view(store, get_claim(store, int(claim["id"])))


def reject_claim(
    store: Store, actor: str | None, ref: str | int, *, reason: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="rejection reason", max_len=300)
    with store.write():
        claim = get_claim(store, ref)
        check_transition("claim", str(claim["status"]), "rejected", CLAIM_STATUSES)
        # Totals stay as the snapshot of what was refused; the lines
        # are released so a corrected batch can gather them again.
        store.execute(
            "DELETE FROM gift_aid_claim_lines WHERE claim_id = ?", (claim["id"],)
        )
        store.execute(
            "UPDATE gift_aid_claims SET status = 'rejected', note = ?" " WHERE id = ?",
            (reason, claim["id"]),
        )
        store.audit(
            actor,
            "gift_aid.claim_reject",
            "gift_aid_claim",
            int(claim["id"]),
            {"code": claim["code"], "reason": reason},
        )
        return _claim_view(store, get_claim(store, int(claim["id"])))


def list_claims(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in CLAIM_STATUSES:
        raise ValidationError(
            f"status must be one of {', '.join(sorted(CLAIM_STATUSES))}"
        )
    sql = "SELECT * FROM gift_aid_claims WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY period_from, code"
    return [_claim_view(store, r) for r in store.all(sql, tuple(params))]


def show_claim(store: Store, ref: str | int) -> dict[str, Any]:
    return _claim_view(store, get_claim(store, ref))


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    eligible = _eligible_payments(store, period_to=on)
    by_source: dict[str, dict[str, int]] = {}
    for row in eligible:
        bucket = by_source.setdefault(
            str(row["source_kind"]),
            {"payments": 0, "amount_cents": 0, "reclaim_cents": 0},
        )
        bucket["payments"] += 1
        bucket["amount_cents"] += int(row["amount_cents"])
        bucket["reclaim_cents"] += reclaim_cents(int(row["amount_cents"]))
    uncovered = store.one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(amount_cents), 0) AS amount"
        " FROM donations p WHERE p.gift_aid = 1 AND NOT EXISTS ("
        " SELECT 1 FROM gift_aid_declarations d WHERE"
        "  ((d.member_id IS NOT NULL AND d.member_id = p.member_id)"
        "   OR (d.member_id IS NULL AND p.member_id IS NULL"
        "       AND LOWER(d.donor_name) = LOWER(p.donor_name)))"
        "  AND p.on_date >= d.covers_from"
        "  AND (d.cancelled_on IS NULL OR p.on_date < d.cancelled_on))",
    )
    claims = store.all(
        "SELECT status, COUNT(*) AS n,"
        " COALESCE(SUM(reclaim_cents), 0) AS reclaim,"
        " COALESCE(SUM(paid_cents), 0) AS paid"
        " FROM gift_aid_claims GROUP BY status"
    )
    by_status = {
        status: {"claims": 0, "reclaim_cents": 0, "paid_cents": 0}
        for status in CLAIM_STATUSES
    }
    for row in claims:
        by_status[str(row["status"])] = {
            "claims": int(row["n"]),
            "reclaim_cents": int(row["reclaim"]),
            "paid_cents": int(row["paid"]),
        }
    declarations = store.one(
        "SELECT SUM(status = 'active') AS active,"
        " SUM(status = 'cancelled') AS cancelled"
        " FROM gift_aid_declarations"
    )
    outstanding = sum(b["reclaim_cents"] for b in by_source.values())
    return {
        "on": on.isoformat(),
        "active_declarations": int(declarations["active"] or 0) if declarations else 0,
        "cancelled_declarations": int(declarations["cancelled"] or 0)
        if declarations
        else 0,
        "outstanding_payments": len(eligible),
        "outstanding_cents": sum(b["amount_cents"] for b in by_source.values()),
        "outstanding_reclaim_cents": outstanding,
        "outstanding_reclaim": format_money(outstanding),
        "oldest_outstanding_on": eligible[0]["on_date"] if eligible else None,
        "outstanding_by_source": by_source,
        "uncovered_flagged_donations": int(uncovered["n"]) if uncovered else 0,
        "uncovered_flagged_cents": int(uncovered["amount"]) if uncovered else 0,
        "claims_by_status": by_status,
        "awaiting_payment_cents": by_status["submitted"]["reclaim_cents"],
        "paid_cents": by_status["paid"]["paid_cents"],
    }
