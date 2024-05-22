"""Insurance policies and claims: what stands behind the railway.

A policy is quoted by an insurer (a customer record), covers one
real asset -- a locomotive, a vehicle, a station -- or the
railway's public/employers' liability, and only becomes cover when
the premium is paid exactly: a part-paid premium buys no cover at
all, so activation refuses anything but the full amount.  The same
asset cannot be double-insured over the same days.

Claims hang off a policy and, where there is one, the incident
that caused them; the incident's date and locomotive must agree
with the claim.  Approval fixes the gross loss, the excess comes
off first, and what is payable erodes an aggregate sum insured, so
a policy that has already paid out near its limit pays only what
cover remains.  Cancelling live cover refunds the premium for the
unused tail of the term; a quote never paid for refunds nothing.
Expiry is derived from the end date, never stored.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import get_customer
from .errors import ConflictError, NotFoundError, ValidationError
from .incidents import get_incident
from .line import get_station
from .mutations import require_actor
from .stock import get_locomotive, get_vehicle
from .store import Store, lookup_code_or_id, next_code, now_iso
from .values import format_money, require_int_range, require_text

POLICY_KINDS = (
    "locomotive",
    "vehicle",
    "station",
    "public_liability",
    "employers_liability",
)
ASSET_KINDS = ("locomotive", "vehicle", "station")
POLICY_STATUSES = ("quoted", "active", "cancelled")
CLAIM_STATUSES = ("reported", "approved", "paid", "rejected", "withdrawn")
PAYMENT_METHODS = ("card", "cash", "bank", "cheque")
CLAIM_REPORT_DAYS = 30
ASSESSMENT_STALE_DAYS = 14


def get_policy(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "insurance_policies", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such insurance policy: {ref!r}")
    return row


def get_claim(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "insurance_claims", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such insurance claim: {ref!r}")
    return row


def _asset_label(store: Store, row: dict[str, Any]) -> str | None:
    if row["kind"] == "locomotive":
        return str(get_locomotive(store, int(row["locomotive_id"]))["number"])
    if row["kind"] == "vehicle":
        return str(get_vehicle(store, int(row["vehicle_id"]))["number"])
    if row["kind"] == "station":
        return str(get_station(store, int(row["station_id"]))["code"])
    return None


def _paid_out_cents(store: Store, policy_id: int) -> int:
    row = store.one(
        "SELECT COALESCE(SUM(payable_cents), 0) AS total"
        " FROM insurance_claims WHERE policy_id = ? AND status = 'paid'",
        (policy_id,),
    )
    return int(row["total"]) if row else 0


def _committed_cents(store: Store, policy_id: int) -> int:
    """Payable already promised: approved claims plus paid ones."""
    row = store.one(
        "SELECT COALESCE(SUM(payable_cents), 0) AS total"
        " FROM insurance_claims WHERE policy_id = ?"
        " AND status IN ('approved', 'paid')",
        (policy_id,),
    )
    return int(row["total"]) if row else 0


def effective_status(row: dict[str, Any], on: date) -> str:
    if row["status"] == "active" and str(row["ends_on"]) < on.isoformat():
        return "expired"
    return str(row["status"])


def _policy_view(
    store: Store, row: dict[str, Any], on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    insurer = get_customer(store, int(row["insurer_id"]))
    paid_out = _paid_out_cents(store, int(row["id"]))
    claims = store.one(
        "SELECT COUNT(*) AS n FROM insurance_claims WHERE policy_id = ?",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "insurer": insurer["code"],
        "insurer_name": insurer["name"],
        "kind": row["kind"],
        "asset": _asset_label(store, row),
        "status": row["status"],
        "effective_status": effective_status(row, on),
        "starts_on": row["starts_on"],
        "ends_on": row["ends_on"],
        "term_days": (
            date.fromisoformat(str(row["ends_on"]))
            - date.fromisoformat(str(row["starts_on"]))
        ).days
        + 1,
        "sum_insured_cents": row["sum_insured_cents"],
        "sum_insured": format_money(int(row["sum_insured_cents"])),
        "premium_cents": row["premium_cents"],
        "excess_cents": row["excess_cents"],
        "premium_paid_on": row["premium_paid_on"],
        "paid_out_cents": paid_out,
        "cover_remaining_cents": int(row["sum_insured_cents"])
        - _committed_cents(store, int(row["id"])),
        "claims": int(claims["n"]) if claims else 0,
        "cancelled_on": row["cancelled_on"],
        "cancel_reason": row["cancel_reason"] or None,
        "refund_cents": row["refund_cents"],
        "renewed_from": (
            get_policy(store, int(row["renewed_from_id"]))["code"]
            if row["renewed_from_id"] is not None
            else None
        ),
        "notes": row["notes"] or None,
    }


def _claim_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    policy = get_policy(store, int(row["policy_id"]))
    incident = (
        get_incident(store, int(row["incident_id"]))
        if row["incident_id"] is not None
        else None
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "policy": policy["code"],
        "incident": incident["code"] if incident is not None else None,
        "occurred_on": row["occurred_on"],
        "reported_on": row["reported_on"],
        "description": row["description"],
        "claimed_cents": row["claimed_cents"],
        "status": row["status"],
        "approved_cents": row["approved_cents"],
        "payable_cents": row["payable_cents"],
        "excess_cents": policy["excess_cents"],
        "decided_on": row["decided_on"],
        "decision_reason": row["decision_reason"] or None,
        "paid_on": row["paid_on"],
    }


def _resolve_asset(
    store: Store, kind: str, asset_ref: str | int | None
) -> dict[str, int | None]:
    ids: dict[str, int | None] = {
        "locomotive_id": None,
        "vehicle_id": None,
        "station_id": None,
    }
    if kind in ASSET_KINDS:
        if asset_ref is None:
            raise ValidationError(f"a {kind} policy needs the {kind} it covers")
        getter = {
            "locomotive": get_locomotive,
            "vehicle": get_vehicle,
            "station": get_station,
        }[kind]
        ids[f"{kind}_id"] = int(getter(store, asset_ref)["id"])
    elif asset_ref is not None:
        raise ValidationError(f"a {kind} policy covers the railway, not one asset")
    return ids


def _check_overlap(
    store: Store,
    *,
    kind: str,
    ids: dict[str, int | None],
    starts_on: date,
    ends_on: date,
    exclude_id: int | None = None,
) -> None:
    column = f"{kind}_id" if kind in ASSET_KINDS else None
    rows = store.all(
        "SELECT * FROM insurance_policies WHERE kind = ?"
        " AND status IN ('quoted', 'active')"
        " AND starts_on <= ? AND ends_on >= ?",
        (kind, ends_on.isoformat(), starts_on.isoformat()),
    )
    for row in rows:
        if exclude_id is not None and int(row["id"]) == exclude_id:
            continue
        if column is not None and int(row[column]) != ids[column]:
            continue
        raise ConflictError(
            f"policy {row['code']} already covers this {kind}"
            f" from {row['starts_on']} to {row['ends_on']};"
            " the same risk is not insured twice"
        )


def quote_policy(
    store: Store,
    actor: str | None,
    *,
    insurer_ref: str | int,
    kind: str,
    starts_on: date,
    ends_on: date,
    sum_insured_cents: int,
    premium_cents: int,
    asset_ref: str | int | None = None,
    excess_cents: int = 0,
    notes: str = "",
    renewed_from_id: int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if kind not in POLICY_KINDS:
        raise ValidationError(f"kind must be one of {', '.join(POLICY_KINDS)}")
    if ends_on < starts_on:
        raise ValidationError("the policy ends before it starts")
    require_int_range(
        sum_insured_cents, what="sum insured cents", low=1, high=10_000_000_000
    )
    require_int_range(premium_cents, what="premium cents", low=1, high=1_000_000_000)
    require_int_range(excess_cents, what="excess cents", low=0, high=1_000_000_000)
    if excess_cents >= sum_insured_cents:
        raise ValidationError("the excess swallows the whole sum insured")
    with store.write():
        insurer = get_customer(store, insurer_ref)
        if insurer["status"] != "active":
            raise ConflictError(
                f"insurer {insurer['code']} is {insurer['status']};"
                " cover is placed with an active insurer"
            )
        ids = _resolve_asset(store, kind, asset_ref)
        _check_overlap(store, kind=kind, ids=ids, starts_on=starts_on, ends_on=ends_on)
        code = next_code(store, "insurance_policies", "POL")
        policy_id = store.execute(
            "INSERT INTO insurance_policies (code, insurer_id, kind,"
            " locomotive_id, vehicle_id, station_id, starts_on,"
            " ends_on, sum_insured_cents, premium_cents, excess_cents,"
            " renewed_from_id, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                insurer["id"],
                kind,
                ids["locomotive_id"],
                ids["vehicle_id"],
                ids["station_id"],
                starts_on.isoformat(),
                ends_on.isoformat(),
                sum_insured_cents,
                premium_cents,
                excess_cents,
                renewed_from_id,
                notes.strip(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "insurance.quote",
            "insurance_policy",
            policy_id,
            {"code": code, "kind": kind, "premium_cents": premium_cents},
        )
        return _policy_view(store, get_policy(store, policy_id))


def activate_policy(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    paid_cents: int,
    method: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if method not in PAYMENT_METHODS:
        raise ValidationError(f"method must be one of {', '.join(PAYMENT_METHODS)}")
    with store.write():
        row = get_policy(store, ref)
        if row["status"] != "quoted":
            raise ConflictError(
                f"policy {row['code']} is {row['status']};"
                " only a quoted policy is activated"
            )
        if paid_cents != int(row["premium_cents"]):
            raise ConflictError(
                f"premium is {format_money(int(row['premium_cents']))};"
                f" {format_money(paid_cents)} buys no cover --"
                " the premium is paid exactly or not at all"
            )
        if on.isoformat() > str(row["ends_on"]):
            raise ConflictError(
                f"policy {row['code']} ended {row['ends_on']};"
                " expired cover cannot be activated after the fact"
            )
        store.execute(
            "UPDATE insurance_policies SET status = 'active',"
            " premium_paid_on = ?, premium_method = ? WHERE id = ?",
            (on.isoformat(), method, row["id"]),
        )
        store.audit(
            actor,
            "insurance.activate",
            "insurance_policy",
            int(row["id"]),
            {"code": row["code"], "premium_cents": paid_cents, "method": method},
        )
        return _policy_view(store, get_policy(store, int(row["id"])), on)


def cancel_policy(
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
        row = get_policy(store, ref)
        if row["status"] == "cancelled":
            raise ConflictError(f"policy {row['code']} is already cancelled")
        refund = 0
        if row["status"] == "active":
            starts = date.fromisoformat(str(row["starts_on"]))
            ends = date.fromisoformat(str(row["ends_on"]))
            if on > ends:
                raise ConflictError(
                    f"policy {row['code']} expired {row['ends_on']};"
                    " there is no live cover left to cancel"
                )
            term_days = (ends - starts).days + 1
            unused_days = max(0, (ends - max(on, starts)).days)
            refund = int(row["premium_cents"]) * unused_days // term_days
        store.execute(
            "UPDATE insurance_policies SET status = 'cancelled',"
            " cancelled_on = ?, cancel_reason = ?, refund_cents = ?"
            " WHERE id = ?",
            (on.isoformat(), reason, refund, row["id"]),
        )
        store.audit(
            actor,
            "insurance.cancel",
            "insurance_policy",
            int(row["id"]),
            {"code": row["code"], "refund_cents": refund},
        )
        return _policy_view(store, get_policy(store, int(row["id"])), on)


def renew_policy(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    premium_cents: int | None = None,
    sum_insured_cents: int | None = None,
    excess_cents: int | None = None,
    term_days: int = 365,
) -> dict[str, Any]:
    """Quote the successor term starting the day after this one ends."""
    actor = require_actor(actor)
    require_int_range(term_days, what="term days", low=1, high=3650)
    with store.write():
        row = get_policy(store, ref)
        if row["status"] == "cancelled":
            raise ConflictError(
                f"policy {row['code']} was cancelled; quote fresh cover instead"
            )
        starts = date.fromisoformat(str(row["ends_on"])) + timedelta(days=1)
        ends = starts + timedelta(days=term_days - 1)
        asset_ref: str | int | None = None
        if row["kind"] in ASSET_KINDS:
            asset_ref = int(row[f"{row['kind']}_id"])
        view = quote_policy(
            store,
            actor,
            insurer_ref=int(row["insurer_id"]),
            kind=str(row["kind"]),
            asset_ref=asset_ref,
            starts_on=starts,
            ends_on=ends,
            sum_insured_cents=(
                sum_insured_cents
                if sum_insured_cents is not None
                else int(row["sum_insured_cents"])
            ),
            premium_cents=(
                premium_cents
                if premium_cents is not None
                else int(row["premium_cents"])
            ),
            excess_cents=(
                excess_cents if excess_cents is not None else int(row["excess_cents"])
            ),
            notes=f"Renewal of {row['code']}",
            renewed_from_id=int(row["id"]),
        )
        store.audit(
            actor,
            "insurance.renew",
            "insurance_policy",
            int(view["id"]),
            {"code": view["code"], "renewed_from": row["code"]},
        )
        return view


def report_claim(
    store: Store,
    actor: str | None,
    *,
    policy_ref: str | int,
    occurred_on: date,
    description: str,
    claimed_cents: int,
    reported_on: date | None = None,
    incident_ref: str | int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    description = require_text(description, what="claim description", max_len=300)
    require_int_range(claimed_cents, what="claimed cents", low=1, high=10_000_000_000)
    reported_on = reported_on or date.today()
    if reported_on < occurred_on:
        raise ValidationError("the claim is reported before the loss happened")
    with store.write():
        policy = get_policy(store, policy_ref)
        if policy["status"] != "active":
            raise ConflictError(
                f"policy {policy['code']} is {policy['status']};"
                " only live cover takes a claim"
            )
        if not (
            str(policy["starts_on"])
            <= occurred_on.isoformat()
            <= str(policy["ends_on"])
        ):
            raise ConflictError(
                f"the loss on {occurred_on} falls outside cover"
                f" {policy['starts_on']} to {policy['ends_on']}"
            )
        if (reported_on - occurred_on).days > CLAIM_REPORT_DAYS:
            raise ConflictError(
                f"reported {(reported_on - occurred_on).days} days after"
                f" the loss; the policy wants notice within"
                f" {CLAIM_REPORT_DAYS} days"
            )
        incident_id = None
        if incident_ref is not None:
            incident = get_incident(store, incident_ref)
            if str(incident["occurred_on"]) != occurred_on.isoformat():
                raise ConflictError(
                    f"incident {incident['code']} happened"
                    f" {incident['occurred_on']}, not {occurred_on}"
                )
            if (
                policy["kind"] == "locomotive"
                and incident["locomotive_id"] is not None
                and int(incident["locomotive_id"]) != int(policy["locomotive_id"])
            ):
                raise ConflictError(
                    f"incident {incident['code']} concerns another"
                    " locomotive than the one this policy covers"
                )
            incident_id = int(incident["id"])
        code = next_code(store, "insurance_claims", "CLM")
        claim_id = store.execute(
            "INSERT INTO insurance_claims (code, policy_id, incident_id,"
            " occurred_on, reported_on, description, claimed_cents,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                policy["id"],
                incident_id,
                occurred_on.isoformat(),
                reported_on.isoformat(),
                description,
                claimed_cents,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "insurance.claim_report",
            "insurance_claim",
            claim_id,
            {"code": code, "policy": policy["code"], "claimed_cents": claimed_cents},
        )
        return _claim_view(store, get_claim(store, claim_id))


def approve_claim(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    approved_cents: int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(approved_cents, what="approved cents", low=1, high=10_000_000_000)
    with store.write():
        row = get_claim(store, ref)
        if row["status"] != "reported":
            raise ConflictError(
                f"claim {row['code']} is {row['status']};"
                " only a reported claim is decided"
            )
        if approved_cents > int(row["claimed_cents"]):
            raise ValidationError(
                "the insurer approves at most what was claimed"
                f" ({format_money(int(row['claimed_cents']))})"
            )
        policy = get_policy(store, int(row["policy_id"]))
        remaining = int(policy["sum_insured_cents"]) - _committed_cents(
            store, int(policy["id"])
        )
        payable = min(max(approved_cents - int(policy["excess_cents"]), 0), remaining)
        store.execute(
            "UPDATE insurance_claims SET status = 'approved',"
            " approved_cents = ?, payable_cents = ?, decided_on = ?"
            " WHERE id = ?",
            (approved_cents, payable, on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "insurance.claim_approve",
            "insurance_claim",
            int(row["id"]),
            {
                "code": row["code"],
                "approved_cents": approved_cents,
                "payable_cents": payable,
            },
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
    reason = require_text(reason, what="rejection reason")
    on = on or date.today()
    with store.write():
        row = get_claim(store, ref)
        if row["status"] != "reported":
            raise ConflictError(
                f"claim {row['code']} is {row['status']};"
                " only a reported claim is decided"
            )
        store.execute(
            "UPDATE insurance_claims SET status = 'rejected',"
            " decided_on = ?, decision_reason = ? WHERE id = ?",
            (on.isoformat(), reason, row["id"]),
        )
        store.audit(
            actor,
            "insurance.claim_reject",
            "insurance_claim",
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
    on = on or date.today()
    if method not in PAYMENT_METHODS:
        raise ValidationError(f"method must be one of {', '.join(PAYMENT_METHODS)}")
    with store.write():
        row = get_claim(store, ref)
        if row["status"] != "approved":
            raise ConflictError(
                f"claim {row['code']} is {row['status']};"
                " only an approved claim is paid"
            )
        store.execute(
            "UPDATE insurance_claims SET status = 'paid', paid_on = ?,"
            " paid_method = ? WHERE id = ?",
            (on.isoformat(), method, row["id"]),
        )
        store.audit(
            actor,
            "insurance.claim_pay",
            "insurance_claim",
            int(row["id"]),
            {"code": row["code"], "payable_cents": row["payable_cents"]},
        )
        return _claim_view(store, get_claim(store, int(row["id"])))


def withdraw_claim(store: Store, actor: str | None, ref: str | int) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        row = get_claim(store, ref)
        if row["status"] not in ("reported", "approved"):
            raise ConflictError(
                f"claim {row['code']} is {row['status']}; it cannot be withdrawn"
            )
        store.execute(
            "UPDATE insurance_claims SET status = 'withdrawn',"
            " approved_cents = NULL, payable_cents = NULL,"
            " decided_on = NULL WHERE id = ?",
            (row["id"],),
        )
        store.audit(
            actor,
            "insurance.claim_withdraw",
            "insurance_claim",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _claim_view(store, get_claim(store, int(row["id"])))


def list_policies(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in POLICY_STATUSES + ("expired",):
        raise ValidationError(f"status must be one of {POLICY_STATUSES} or expired")
    if kind is not None and kind not in POLICY_KINDS:
        raise ValidationError(f"kind must be one of {', '.join(POLICY_KINDS)}")
    on = on or date.today()
    rows = store.all("SELECT * FROM insurance_policies ORDER BY ends_on, id")
    views = [_policy_view(store, r, on) for r in rows]
    if status is not None:
        views = [v for v in views if v["effective_status"] == status]
    if kind is not None:
        views = [v for v in views if v["kind"] == kind]
    return views


def show_policy(store: Store, ref: str | int, on: date | None = None) -> dict[str, Any]:
    row = get_policy(store, ref)
    view = _policy_view(store, row, on)
    claims = store.all(
        "SELECT * FROM insurance_claims WHERE policy_id = ? ORDER BY id",
        (row["id"],),
    )
    view["claim_list"] = [_claim_view(store, c) for c in claims]
    return view


def list_claims(
    store: Store, *, status: str | None = None, policy_ref: str | int | None = None
) -> list[dict[str, Any]]:
    if status is not None and status not in CLAIM_STATUSES:
        raise ValidationError(f"status must be one of {', '.join(CLAIM_STATUSES)}")
    rows = store.all("SELECT * FROM insurance_claims ORDER BY reported_on, id")
    if policy_ref is not None:
        policy = get_policy(store, policy_ref)
        rows = [r for r in rows if int(r["policy_id"]) == int(policy["id"])]
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    return [_claim_view(store, r) for r in rows]


def cover_check(
    store: Store,
    *,
    kind: str,
    on: date,
    asset_ref: str | int | None = None,
) -> dict[str, Any]:
    """Is this risk covered on this date?  Every reason it is not."""
    if kind not in POLICY_KINDS:
        raise ValidationError(f"kind must be one of {', '.join(POLICY_KINDS)}")
    ids = _resolve_asset(store, kind, asset_ref)
    column = f"{kind}_id" if kind in ASSET_KINDS else None
    rows = store.all(
        "SELECT * FROM insurance_policies WHERE kind = ? ORDER BY starts_on",
        (kind,),
    )
    if column is not None:
        rows = [r for r in rows if int(r[column]) == ids[column]]
    covering = [
        r
        for r in rows
        if r["status"] == "active"
        and str(r["starts_on"]) <= on.isoformat() <= str(r["ends_on"])
    ]
    reasons: list[str] = []
    if not covering:
        if not rows:
            reasons.append(f"no {kind} policy has ever been quoted")
        for row in rows:
            if row["status"] == "quoted":
                reasons.append(
                    f"policy {row['code']} is only quoted;"
                    " the premium has not been paid"
                )
            elif row["status"] == "cancelled":
                reasons.append(f"policy {row['code']} was cancelled")
            elif str(row["ends_on"]) < on.isoformat():
                reasons.append(f"policy {row['code']} expired {row['ends_on']}")
            elif str(row["starts_on"]) > on.isoformat():
                reasons.append(f"policy {row['code']} starts {row['starts_on']}")
    return {
        "kind": kind,
        "asset": _asset_label(store, covering[0]) if covering else asset_ref,
        "on": on.isoformat(),
        "covered": bool(covering),
        "policy": covering[0]["code"] if covering else None,
        "cover_remaining_cents": (
            int(covering[0]["sum_insured_cents"])
            - _committed_cents(store, int(covering[0]["id"]))
            if covering
            else 0
        ),
        "reasons": reasons,
    }


def insurance_due(
    store: Store, *, on: date | None = None, within_days: int = 60
) -> dict[str, Any]:
    on = on or date.today()
    require_int_range(within_days, what="within days", low=0, high=730)
    horizon = (on + timedelta(days=within_days)).isoformat()
    expiring = [
        _policy_view(store, r, on)
        for r in store.all(
            "SELECT * FROM insurance_policies WHERE status = 'active'"
            " AND ends_on BETWEEN ? AND ? ORDER BY ends_on",
            (on.isoformat(), horizon),
        )
    ]
    unpaid_quotes = [
        _policy_view(store, r, on)
        for r in store.all(
            "SELECT * FROM insurance_policies WHERE status = 'quoted'"
            " AND starts_on <= ? ORDER BY starts_on",
            (horizon,),
        )
    ]
    stale = [
        _claim_view(store, r)
        for r in store.all(
            "SELECT * FROM insurance_claims WHERE status = 'reported'"
            " AND reported_on <= ? ORDER BY reported_on",
            ((on - timedelta(days=ASSESSMENT_STALE_DAYS)).isoformat(),),
        )
    ]
    awaiting_payment = [
        _claim_view(store, r)
        for r in store.all(
            "SELECT * FROM insurance_claims WHERE status = 'approved'"
            " ORDER BY decided_on"
        )
    ]
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "expiring_policies": expiring,
        "unpaid_quotes": unpaid_quotes,
        "stale_claims": stale,
        "claims_awaiting_payment": awaiting_payment,
    }


def insurance_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    policies = store.all(
        "SELECT * FROM insurance_policies WHERE starts_on BETWEEN ? AND ?"
        " ORDER BY id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    claims = store.all(
        "SELECT * FROM insurance_claims WHERE occurred_on BETWEEN ? AND ?"
        " ORDER BY id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    premium = sum(int(p["premium_cents"]) for p in policies if p["status"] == "active")
    paid = sum(int(c["payable_cents"] or 0) for c in claims if c["status"] == "paid")
    by_kind: dict[str, dict[str, int]] = {}
    for policy in policies:
        bucket = by_kind.setdefault(
            str(policy["kind"]), {"policies": 0, "premium_cents": 0}
        )
        bucket["policies"] += 1
        if policy["status"] == "active":
            bucket["premium_cents"] += int(policy["premium_cents"])
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "policies": len(policies),
        "active_policies": sum(1 for p in policies if p["status"] == "active"),
        "premium_cents": premium,
        "refunds_cents": sum(int(p["refund_cents"]) for p in policies),
        "claims": len(claims),
        "claims_paid": sum(1 for c in claims if c["status"] == "paid"),
        "claims_rejected": sum(1 for c in claims if c["status"] == "rejected"),
        "claimed_cents": sum(int(c["claimed_cents"]) for c in claims),
        "paid_out_cents": paid,
        "loss_ratio_percent": round(100.0 * paid / premium, 1) if premium else None,
        "by_kind": [
            {"kind": kind, **values} for kind, values in sorted(by_kind.items())
        ],
    }
