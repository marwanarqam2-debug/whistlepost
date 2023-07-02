"""Grant funding: awards, match funding and claims against spend.

Heritage railways are rebuilt with other people's money, and grant
money is never simply handed over.  An award names a funder, a
purpose, a window and a match rate: the funder pays that share of
eligible spend, so drawing the whole award means first spending
more than the award is worth.  Eligible costs are recorded against
the grant inside its window, a claim gathers the unclaimed costs
of a period and prices the funder's share exactly in cents, capped
by what is left of the award, and the costs it gathers cannot be
claimed twice.

A claim is drafted, submitted, then paid (never more than was
claimed) or rejected, which releases its costs to be claimed again
in a later period.  Completing a grant needs no claim still in
flight, and whatever award was never drawn is named as forfeited
rather than quietly forgotten.  The due list watches the two ways
grant money is lost: a window closing with award unclaimed, and a
submitted claim sitting unpaid.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .appeals import get_appeal
from .billing import next_code
from .errors import ConflictError, NotFoundError, ValidationError
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import require_int_range, require_text

PURPOSES = (
    "locomotive",
    "rolling_stock",
    "station",
    "track",
    "museum",
    "accessibility",
    "general",
)
STATUSES: dict[str, tuple[str, ...]] = {
    "offered": ("active", "withdrawn"),
    "active": ("completed", "withdrawn"),
    "completed": (),
    "withdrawn": (),
}
COST_CATEGORIES = (
    "materials",
    "contractors",
    "transport",
    "inspection",
    "professional_fees",
    "other",
)
CLAIM_STATUSES: dict[str, tuple[str, ...]] = {
    "draft": ("submitted",),
    "submitted": ("paid", "rejected"),
    "paid": (),
    "rejected": (),
}
# A submitted claim unpaid after this many days is chased.
CLAIM_CHASE_DAYS = 30


def get_grant(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "grant_awards",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such grant award: {ref!r}")
    return row


def _totals(store: Store, grant_id: int) -> dict[str, int]:
    costs = store.one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total,"
        " COALESCE(SUM(CASE WHEN claim_id IS NULL"
        " THEN amount_cents ELSE 0 END), 0) AS unclaimed"
        " FROM grant_costs WHERE grant_id = ?",
        (grant_id,),
    )
    claims = store.one(
        "SELECT"
        " COALESCE(SUM(CASE WHEN status IN ('submitted', 'paid')"
        " THEN claimed_cents ELSE 0 END), 0) AS claimed,"
        " COALESCE(SUM(CASE WHEN status = 'paid'"
        " THEN paid_cents ELSE 0 END), 0) AS paid"
        " FROM grant_claims WHERE grant_id = ?",
        (grant_id,),
    )
    return {
        "eligible_spend_cents": int(costs["total"]) if costs else 0,
        "unclaimed_spend_cents": int(costs["unclaimed"]) if costs else 0,
        "claimed_cents": int(claims["claimed"]) if claims else 0,
        "paid_cents": int(claims["paid"]) if claims else 0,
    }


def _claim_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "period_from": row["period_from"],
        "period_to": row["period_to"],
        "eligible_cents": row["eligible_cents"],
        "claimed_cents": row["claimed_cents"],
        "status": row["status"],
        "submitted_on": row["submitted_on"],
        "paid_on": row["paid_on"],
        "paid_cents": row["paid_cents"],
        "reference": row["reference"],
        "note": row["note"],
    }


def _view(store: Store, row: dict[str, Any], on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    totals = _totals(store, int(row["id"]))
    awarded = int(row["awarded_cents"])
    match = int(row["match_percent"])
    # Eligible spend needed to draw the whole award at this rate.
    spend_to_draw_all = -(-awarded * 100 // match)
    appeal_code = None
    if row["appeal_id"] is not None:
        appeal = store.one("SELECT code FROM appeals WHERE id = ?", (row["appeal_id"],))
        appeal_code = str(appeal["code"]) if appeal else None
    ends = date.fromisoformat(str(row["ends_on"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "funder": row["funder"],
        "title": row["title"],
        "purpose": row["purpose"],
        "status": row["status"],
        "awarded_cents": awarded,
        "match_percent": match,
        "starts_on": row["starts_on"],
        "ends_on": row["ends_on"],
        "appeal": appeal_code,
        "eligible_spend_cents": totals["eligible_spend_cents"],
        "unclaimed_spend_cents": totals["unclaimed_spend_cents"],
        "claimed_cents": totals["claimed_cents"],
        "paid_cents": totals["paid_cents"],
        "remaining_award_cents": awarded - totals["claimed_cents"],
        "spend_to_draw_all_cents": spend_to_draw_all,
        "spend_shortfall_cents": max(
            0, spend_to_draw_all - totals["eligible_spend_cents"]
        ),
        "days_to_close": (ends - on).days if row["status"] == "active" else None,
        "note": row["note"],
        "claims": [
            _claim_view(claim)
            for claim in store.all(
                "SELECT * FROM grant_claims WHERE grant_id = ?"
                " ORDER BY period_from, id",
                (row["id"],),
            )
        ],
        "costs": [
            {
                "id": cost["id"],
                "spent_on": cost["spent_on"],
                "category": cost["category"],
                "description": cost["description"],
                "amount_cents": cost["amount_cents"],
                "invoice_ref": cost["invoice_ref"],
                "claim_id": cost["claim_id"],
            }
            for cost in store.all(
                "SELECT * FROM grant_costs WHERE grant_id = ?" " ORDER BY spent_on, id",
                (row["id"],),
            )
        ],
    }


def create_grant(
    store: Store,
    actor: str,
    *,
    funder: str,
    title: str,
    purpose: str,
    awarded_cents: int,
    match_percent: int,
    starts_on: date,
    ends_on: date,
    appeal_ref: str | int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    funder = require_text(funder, what="funder", max_len=120)
    title = require_text(title, what="grant title", max_len=200)
    if purpose not in PURPOSES:
        raise ValidationError(f"purpose must be one of {', '.join(PURPOSES)}")
    require_int_range(awarded_cents, what="awarded amount", low=1, high=10**12)
    require_int_range(match_percent, what="match percent", low=1, high=100)
    if ends_on <= starts_on:
        raise ValidationError("the grant window ends before it starts")
    with store.write():
        appeal_id = None
        if appeal_ref is not None:
            appeal_id = int(get_appeal(store, appeal_ref)["id"])
        code = next_code(store, "grant_awards", "GRT")
        grant_id = store.execute(
            "INSERT INTO grant_awards (code, funder, title, purpose,"
            " awarded_cents, match_percent, starts_on, ends_on,"
            " appeal_id, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'offered', ?)",
            (
                code,
                funder,
                title,
                purpose,
                awarded_cents,
                match_percent,
                starts_on.isoformat(),
                ends_on.isoformat(),
                appeal_id,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "grant.create",
            "grant_award",
            grant_id,
            {"code": code, "funder": funder, "awarded_cents": awarded_cents},
        )
        return _view(store, get_grant(store, grant_id))


def _set_status(
    store: Store,
    actor: str,
    ref: str | int,
    target: str,
    *,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        grant = get_grant(store, ref)
        check_transition("grant", grant["status"], target, STATUSES)
        if target == "completed":
            in_flight = store.one(
                "SELECT COUNT(*) AS n FROM grant_claims"
                " WHERE grant_id = ? AND status IN ('draft', 'submitted')",
                (grant["id"],),
            )
            if in_flight and int(in_flight["n"]):
                raise ConflictError(
                    "claims are still in flight; settle them before"
                    " completing the grant"
                )
        if target == "withdrawn":
            paid = _totals(store, int(grant["id"]))["paid_cents"]
            if paid:
                raise ConflictError(
                    "grant money has already been paid; it cannot"
                    " simply be withdrawn"
                )
            note = require_text(note, what="withdrawal reason", max_len=300)
        store.execute(
            "UPDATE grant_awards SET status = ?, note = ? WHERE id = ?",
            (target, note or grant["note"], grant["id"]),
        )
        store.audit(
            actor,
            f"grant.{target}",
            "grant_award",
            int(grant["id"]),
            {"code": grant["code"], "note": note},
        )
        view = _view(store, get_grant(store, int(grant["id"])))
        if target == "completed":
            view["forfeited_cents"] = view["remaining_award_cents"]
        return view


def accept_grant(store: Store, actor: str, ref: str | int) -> dict[str, Any]:
    return _set_status(store, actor, ref, "active")


def complete_grant(
    store: Store, actor: str, ref: str | int, *, note: str = ""
) -> dict[str, Any]:
    return _set_status(store, actor, ref, "completed", note=note)


def withdraw_grant(
    store: Store, actor: str, ref: str | int, *, note: str
) -> dict[str, Any]:
    return _set_status(store, actor, ref, "withdrawn", note=note)


def add_cost(
    store: Store,
    actor: str,
    ref: str | int,
    *,
    spent_on: date,
    category: str,
    description: str,
    amount_cents: int,
    invoice_ref: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    description = require_text(description, what="cost description", max_len=200)
    if category not in COST_CATEGORIES:
        raise ValidationError(f"category must be one of {', '.join(COST_CATEGORIES)}")
    require_int_range(amount_cents, what="cost amount", low=1, high=10**12)
    with store.write():
        grant = get_grant(store, ref)
        if grant["status"] != "active":
            raise ConflictError(
                f"grant {grant['code']} is {grant['status']};"
                " costs are recorded against an active grant"
            )
        if not (
            date.fromisoformat(str(grant["starts_on"]))
            <= spent_on
            <= date.fromisoformat(str(grant["ends_on"]))
        ):
            raise ValidationError(
                "the cost falls outside the grant window"
                f" ({grant['starts_on']} to {grant['ends_on']})"
            )
        cost_id = store.execute(
            "INSERT INTO grant_costs (grant_id, spent_on, category,"
            " description, amount_cents, invoice_ref, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                grant["id"],
                spent_on.isoformat(),
                category,
                description,
                amount_cents,
                invoice_ref.strip()[:80],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "grant.cost",
            "grant_award",
            int(grant["id"]),
            {"code": grant["code"], "cost_id": cost_id},
        )
        return _view(store, get_grant(store, int(grant["id"])))


def build_claim(
    store: Store,
    actor: str,
    ref: str | int,
    *,
    period_from: date,
    period_to: date,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if period_to < period_from:
        raise ValidationError("the claim period ends before it starts")
    with store.write():
        grant = get_grant(store, ref)
        if grant["status"] != "active":
            raise ConflictError(
                f"grant {grant['code']} is {grant['status']};"
                " claims are built on an active grant"
            )
        if period_from < date.fromisoformat(
            str(grant["starts_on"])
        ) or period_to > date.fromisoformat(str(grant["ends_on"])):
            raise ValidationError("the claim period falls outside the grant window")
        overlap = store.one(
            "SELECT id FROM grant_claims WHERE grant_id = ?"
            " AND status <> 'rejected'"
            " AND period_from <= ? AND period_to >= ?",
            (grant["id"], period_to.isoformat(), period_from.isoformat()),
        )
        if overlap is not None:
            raise ConflictError("the claim period overlaps an existing claim")
        costs = store.all(
            "SELECT * FROM grant_costs WHERE grant_id = ?"
            " AND claim_id IS NULL AND spent_on BETWEEN ? AND ?"
            " ORDER BY spent_on, id",
            (grant["id"], period_from.isoformat(), period_to.isoformat()),
        )
        eligible = sum(int(cost["amount_cents"]) for cost in costs)
        if eligible == 0:
            raise ConflictError("no unclaimed eligible costs fall in that period")
        totals = _totals(store, int(grant["id"]))
        remaining = int(grant["awarded_cents"]) - totals["claimed_cents"]
        if remaining <= 0:
            raise ConflictError("the award is already fully claimed")
        share = eligible * int(grant["match_percent"]) // 100
        claimed = min(share, remaining)
        if claimed == 0:
            raise ConflictError("the funder's share of that spend rounds to nothing")
        claim_id = store.execute(
            "INSERT INTO grant_claims (grant_id, period_from, period_to,"
            " eligible_cents, claimed_cents, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'draft', ?)",
            (
                grant["id"],
                period_from.isoformat(),
                period_to.isoformat(),
                eligible,
                claimed,
                now_iso(),
            ),
        )
        for cost in costs:
            store.execute(
                "UPDATE grant_costs SET claim_id = ? WHERE id = ?",
                (claim_id, cost["id"]),
            )
        store.audit(
            actor,
            "grant.claim",
            "grant_award",
            int(grant["id"]),
            {"code": grant["code"], "claim_id": claim_id, "claimed": claimed},
        )
        view = _view(store, get_grant(store, int(grant["id"])))
        view["claim_id"] = claim_id
        return view


def _get_claim(store: Store, grant: dict[str, Any], claim_id: int) -> dict[str, Any]:
    row = store.one(
        "SELECT * FROM grant_claims WHERE id = ? AND grant_id = ?",
        (claim_id, grant["id"]),
    )
    if row is None:
        raise NotFoundError(f"no claim {claim_id} on grant {grant['code']}")
    return row


def submit_claim(
    store: Store,
    actor: str,
    ref: str | int,
    claim_id: int,
    *,
    on: date | None = None,
    reference: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        grant = get_grant(store, ref)
        claim = _get_claim(store, grant, claim_id)
        check_transition("grant claim", claim["status"], "submitted", CLAIM_STATUSES)
        store.execute(
            "UPDATE grant_claims SET status = 'submitted',"
            " submitted_on = ?, reference = ? WHERE id = ?",
            (on.isoformat(), reference.strip()[:80], claim_id),
        )
        store.audit(
            actor,
            "grant.submit_claim",
            "grant_award",
            int(grant["id"]),
            {"code": grant["code"], "claim_id": claim_id},
        )
        return _view(store, get_grant(store, int(grant["id"])), on)


def pay_claim(
    store: Store,
    actor: str,
    ref: str | int,
    claim_id: int,
    *,
    paid_cents: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        grant = get_grant(store, ref)
        claim = _get_claim(store, grant, claim_id)
        check_transition("grant claim", claim["status"], "paid", CLAIM_STATUSES)
        amount = int(claim["claimed_cents"]) if paid_cents is None else paid_cents
        require_int_range(amount, what="paid amount", low=1, high=10**12)
        if amount > int(claim["claimed_cents"]):
            raise ValidationError("the funder cannot pay more than was claimed")
        if claim["submitted_on"] and on < date.fromisoformat(
            str(claim["submitted_on"])
        ):
            raise ValidationError("payment predates submission")
        store.execute(
            "UPDATE grant_claims SET status = 'paid', paid_on = ?,"
            " paid_cents = ? WHERE id = ?",
            (on.isoformat(), amount, claim_id),
        )
        store.audit(
            actor,
            "grant.pay_claim",
            "grant_award",
            int(grant["id"]),
            {"code": grant["code"], "claim_id": claim_id, "paid": amount},
        )
        return _view(store, get_grant(store, int(grant["id"])), on)


def reject_claim(
    store: Store,
    actor: str,
    ref: str | int,
    claim_id: int,
    *,
    note: str,
) -> dict[str, Any]:
    actor = require_actor(actor)
    note = require_text(note, what="rejection reason", max_len=300)
    with store.write():
        grant = get_grant(store, ref)
        claim = _get_claim(store, grant, claim_id)
        check_transition("grant claim", claim["status"], "rejected", CLAIM_STATUSES)
        store.execute(
            "UPDATE grant_costs SET claim_id = NULL WHERE claim_id = ?",
            (claim_id,),
        )
        store.execute(
            "UPDATE grant_claims SET status = 'rejected', note = ?" " WHERE id = ?",
            (note, claim_id),
        )
        store.audit(
            actor,
            "grant.reject_claim",
            "grant_award",
            int(grant["id"]),
            {"code": grant["code"], "claim_id": claim_id, "note": note},
        )
        return _view(store, get_grant(store, int(grant["id"])))


def show(store: Store, ref: str | int, *, on: date | None = None) -> dict[str, Any]:
    return _view(store, get_grant(store, ref), on)


def list_grants(
    store: Store,
    *,
    status: str | None = None,
    purpose: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(sorted(STATUSES))}")
    if purpose is not None and purpose not in PURPOSES:
        raise ValidationError(f"purpose must be one of {', '.join(PURPOSES)}")
    sql = "SELECT * FROM grant_awards WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if purpose is not None:
        sql += " AND purpose = ?"
        params.append(purpose)
    sql += " ORDER BY ends_on, code"
    return [_view(store, row, on) for row in store.all(sql, tuple(params))]


def due(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    closing: list[dict[str, Any]] = []
    for grant in list_grants(store, status="active", on=on):
        ends = date.fromisoformat(str(grant["ends_on"]))
        if ends <= on + timedelta(days=90) and grant["remaining_award_cents"] > 0:
            closing.append(
                {
                    "grant": grant["code"],
                    "funder": grant["funder"],
                    "ends_on": grant["ends_on"],
                    "days_to_close": (ends - on).days,
                    "remaining_award_cents": grant["remaining_award_cents"],
                    "spend_shortfall_cents": grant["spend_shortfall_cents"],
                }
            )
    stale = store.all(
        "SELECT c.*, g.code AS grant_code FROM grant_claims c"
        " JOIN grant_awards g ON g.id = c.grant_id"
        " WHERE c.status = 'submitted' AND c.submitted_on <= ?"
        " ORDER BY c.submitted_on",
        ((on - timedelta(days=CLAIM_CHASE_DAYS)).isoformat(),),
    )
    return {
        "on": on.isoformat(),
        "closing_with_unclaimed": closing,
        "closing_count": len(closing),
        "at_risk_cents": sum(int(entry["remaining_award_cents"]) for entry in closing),
        "unpaid_claims": [
            {
                "grant": row["grant_code"],
                "claim_id": row["id"],
                "claimed_cents": row["claimed_cents"],
                "submitted_on": row["submitted_on"],
                "days_waiting": (
                    on - date.fromisoformat(str(row["submitted_on"]))
                ).days,
            }
            for row in stale
        ],
    }


def grants_report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    grants = list_grants(store, on=on)
    by_status: dict[str, int] = {}
    by_purpose: dict[str, dict[str, int]] = {}
    for grant in grants:
        by_status[grant["status"]] = by_status.get(grant["status"], 0) + 1
        bucket = by_purpose.setdefault(
            grant["purpose"],
            {"grants": 0, "awarded_cents": 0, "paid_cents": 0},
        )
        bucket["grants"] += 1
        bucket["awarded_cents"] += int(grant["awarded_cents"])
        bucket["paid_cents"] += int(grant["paid_cents"])
    active = [g for g in grants if g["status"] == "active"]
    return {
        "on": on.isoformat(),
        "grants": len(grants),
        "by_status": by_status,
        "by_purpose": by_purpose,
        "awarded_cents": sum(int(g["awarded_cents"]) for g in grants),
        "eligible_spend_cents": sum(int(g["eligible_spend_cents"]) for g in grants),
        "claimed_cents": sum(int(g["claimed_cents"]) for g in grants),
        "paid_cents": sum(int(g["paid_cents"]) for g in grants),
        "active_remaining_cents": sum(int(g["remaining_award_cents"]) for g in active),
        "funders": sorted({str(g["funder"]) for g in grants}),
    }
