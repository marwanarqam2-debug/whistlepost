"""Legacies: pledged bequests, estates in probate, restricted funds.

A heritage railway lives partly on money left in wills, and that
money arrives slowly and with strings attached.  This module keeps
the whole pipeline honest, from a living supporter's pledge to the
last pound of an estate being spent on the purpose the will named.

A *pledge* is a living supporter's stated intention: a pecuniary
legacy (a fixed sum, so an estimate is required), a residuary share
(a percentage of what is left, 1-100), or a specific asset (which
must be described).  Every pledge is either unrestricted or
restricted to one fund category with the purpose in words.  A pledge
is pledged, then confirmed in writing, and may be withdrawn with a
reason; it can only become *matured* by an estate being opened
against it -- nobody marks a supporter dead by editing a status.

An *estate* opens on notification of a death, optionally against a
pledge (which matures, and whose kind and restriction are inherited
unless the will states otherwise).  It moves notified -> probate
(application lodged) -> administering (grant of probate recorded;
the grant cannot predate the death) -> distributing -> closed, with
a contested branch that remembers where it came from and blocks
distribution until resolved.  Expected value is an estimate that can
be revised with a reason; the final entitlement, once the executors
state it, is a ceiling receipts can never pass.  Before the grant,
only interim receipts are allowed, capped at half the expected
value, because the charity does not yet know the will will stand.

Money is derived, never asserted.  Received is the sum of receipt
instalments; legal and administration costs are a ledger against
the estate and reduce the net; allocations carve the net received
balance into named purposes and can never exceed what is received,
net of costs, and not yet allocated.  A restricted estate may only
allocate to its own fund category; an unrestricted one anywhere.
Allocations may name an appeal (whose purpose must match the
category) or an approved budget and cost centre with a real
expenditure line.  Spending draws an allocation down and cannot
overspend it; an unspent allocation can be released back to the
estate with a reason.  Costs are sanity-gated: cumulative costs may
not pass the greater of what has been received and what is expected,
and may not eat money already allocated.

Closing is reconciliation, not opinion: the final entitlement must
be known, received in full, and every net cent allocated.  A
shortfall -- the estate will pay less than the entitlement -- is
written off only through a proposal approved by a second person.
Executors are acknowledged once, on the record, and memorial
recognition (a plaque, or naming) is gated on money actually
received, not promised.  Staleness in probate, unacknowledged
executors, contested estates and unallocated balances are derived
for the due list; the pipeline report totals pledged estimates,
estates by status, expected against received against allocated
against spent, and restricted balances by category.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .appeals import get_appeal
from .budgets import COST_CENTRES, get_budget
from .errors import ConflictError, NotFoundError, ValidationError
from .membership import get_member
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso
from .values import format_money, require_choice, require_int_range, require_text

Ref = str | int

LEGACY_KINDS = ("pecuniary", "residuary_share", "specific_asset")
FUND_CATEGORIES = (
    "locomotive",
    "rolling_stock",
    "track",
    "stations",
    "education",
    "general",
)
RESTRICTIONS = ("unrestricted", *FUND_CATEGORIES)
# Appeals spell the station purpose in the singular; map, don't fork.
APPEAL_PURPOSE_CATEGORY = {
    "locomotive": "locomotive",
    "rolling_stock": "rolling_stock",
    "station": "stations",
    "track": "track",
    "general": "general",
}
PLEDGE_STATUSES: dict[str, tuple[str, ...]] = {
    "pledged": ("confirmed", "withdrawn"),
    "confirmed": ("withdrawn",),
    "withdrawn": (),
    "matured": (),
}
ESTATE_STATUSES: dict[str, tuple[str, ...]] = {
    "notified": ("probate", "contested"),
    "probate": ("administering", "contested"),
    "administering": ("distributing", "contested", "closed"),
    "distributing": ("contested", "closed"),
    "contested": ("notified", "probate", "administering", "distributing"),
    "closed": (),
}
OPEN_ESTATE_STATUSES = ("notified", "probate", "administering", "distributing")
RECEIPT_METHODS = ("transfer", "cheque", "cash", "asset_sale")
COST_KINDS = ("legal", "administration", "valuation", "tax", "other")
ACKNOWLEDGEMENT_METHODS = ("letter", "email", "phone", "visit")
RECOGNITION_KINDS = ("plaque", "naming")
# Recognition is earned by money banked, not money promised.
RECOGNITION_THRESHOLDS_CENTS = {"plaque": 500_000, "naming": 2_500_000}
INTERIM_CAP_PERCENT = 50
STALE_PROBATE_DAYS = 180
STALE_NOTIFIED_DAYS = 90
ACKNOWLEDGE_DUE_DAYS = 14
UNCONFIRMED_PLEDGE_DAYS = 365
MAX_MONEY_CENTS = 10_000_000_000


def _get(store: Store, table: str, ref: Ref, what: str) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, table, "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such {what}: {ref!r}")
    return row


def get_pledge(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "legacies_pledges", ref, "legacy pledge")


def get_estate(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "legacies_estates", ref, "estate")


def get_receipt(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "legacies_receipts", ref, "legacy receipt")


def get_allocation(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "legacies_allocations", ref, "legacy allocation")


def get_recognition(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "legacies_recognitions", ref, "legacy recognition")


def get_writeoff(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "legacies_writeoffs", ref, "legacy write-off")


def _optional_text(text: str, *, what: str, max_len: int) -> str:
    value = text.strip() if isinstance(text, str) else ""
    if len(value) > max_len:
        raise ValidationError(f"{what} is longer than {max_len} characters")
    return value


def _check_terms(
    kind: str,
    amount_cents: int,
    share_percent: int | None,
    asset_description: str,
    restriction_category: str,
    restriction_text: str,
    *,
    amount_what: str,
) -> tuple[int, int | None, str, str]:
    """The kind/restriction matrix shared by pledges and estates.

    Returns the normalised (amount, share, asset, restriction text).
    A pecuniary legacy is a sum, so the amount must be stated; a
    residuary share is a percentage and the amount is only an
    estimate; a specific asset must be described and any amount is
    a valuation.  Stray fields for the wrong kind are refused rather
    than silently stored, so the record can never contradict itself.
    """
    require_choice(kind, LEGACY_KINDS, "kind")
    require_choice(restriction_category, RESTRICTIONS, "restriction_category")
    amount_cents = require_int_range(
        amount_cents, what=amount_what, low=0, high=MAX_MONEY_CENTS
    )
    asset_description = _optional_text(
        asset_description, what="asset description", max_len=500
    )
    restriction_text = _optional_text(
        restriction_text, what="restriction text", max_len=500
    )
    if kind == "pecuniary":
        if amount_cents <= 0:
            raise ValidationError(f"a pecuniary legacy needs a positive {amount_what}")
        if share_percent is not None:
            raise ValidationError("a pecuniary legacy has no residuary share")
        if asset_description:
            raise ValidationError("a pecuniary legacy names no specific asset")
    elif kind == "residuary_share":
        if share_percent is None:
            raise ValidationError("a residuary legacy needs a share percent")
        share_percent = require_int_range(
            share_percent, what="share_percent", low=1, high=100
        )
        if asset_description:
            raise ValidationError("a residuary legacy names no specific asset")
    else:  # specific_asset
        if not asset_description:
            raise ValidationError("a specific-asset legacy must describe the asset")
        if share_percent is not None:
            raise ValidationError("a specific-asset legacy has no residuary share")
    if restriction_category == "unrestricted":
        if restriction_text:
            raise ValidationError(
                "an unrestricted legacy carries no restriction text; "
                "name a restriction category instead"
            )
    elif not restriction_text:
        raise ValidationError(
            f"a legacy restricted to {restriction_category} needs the "
            "restriction in words"
        )
    return amount_cents, share_percent, asset_description, restriction_text


def _check_not_future(what: str, day: date, on: date) -> None:
    if day > on:
        raise ValidationError(f"{what} {day.isoformat()} is in the future")


# ---------------------------------------------------------------- pledges


def _pledge_view(row: dict[str, Any], on: date) -> dict[str, Any]:
    pledged_on = date.fromisoformat(str(row["pledged_on"]))
    age_days = (on - pledged_on).days
    return {
        "id": row["id"],
        "code": row["code"],
        "supporter_name": row["supporter_name"],
        "member": row.get("member_code"),
        "contact_email": row["contact_email"],
        "contact_phone": row["contact_phone"],
        "kind": row["kind"],
        "estimated_cents": row["estimated_cents"],
        "estimated": format_money(int(row["estimated_cents"])),
        "share_percent": row["share_percent"],
        "asset_description": row["asset_description"],
        "restriction_category": row["restriction_category"],
        "restriction_text": row["restriction_text"],
        "restricted": row["restriction_category"] != "unrestricted",
        "status": row["status"],
        "pledged_on": row["pledged_on"],
        "confirmed_on": row["confirmed_on"],
        "withdrawn_on": row["withdrawn_on"],
        "withdrawn_reason": row["withdrawn_reason"],
        "matured_on": row["matured_on"],
        "age_days": age_days,
        "unconfirmed_stale": (
            row["status"] == "pledged" and age_days > UNCONFIRMED_PLEDGE_DAYS
        ),
        "notes": row["notes"],
    }


def _pledge_row(store: Store, pledge_id: int) -> dict[str, Any]:
    row = store.one(
        "SELECT p.*, m.code AS member_code FROM legacies_pledges p"
        " LEFT JOIN members m ON m.id = p.member_id WHERE p.id = ?",
        (pledge_id,),
    )
    if row is None:  # pragma: no cover - just inserted/loaded
        raise NotFoundError(f"no such legacy pledge: {pledge_id}")
    return row


def add_pledge(
    store: Store,
    actor: str | None,
    *,
    supporter_name: str,
    kind: str,
    estimated_cents: int = 0,
    share_percent: int | None = None,
    asset_description: str = "",
    restriction_category: str = "unrestricted",
    restriction_text: str = "",
    member_ref: Ref | None = None,
    contact_email: str = "",
    contact_phone: str = "",
    pledged_on: date | None = None,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    supporter_name = require_text(supporter_name, what="supporter name", max_len=120)
    contact_email = _optional_text(contact_email, what="contact email", max_len=120)
    if contact_email and "@" not in contact_email:
        raise ValidationError(f"invalid contact email: {contact_email!r}")
    contact_phone = _optional_text(contact_phone, what="contact phone", max_len=40)
    estimated_cents, share_percent, asset_description, restriction_text = _check_terms(
        kind,
        estimated_cents,
        share_percent,
        asset_description,
        restriction_category,
        restriction_text,
        amount_what="estimated value",
    )
    on = on or date.today()
    pledged_on = pledged_on or on
    _check_not_future("pledged_on", pledged_on, on)
    with store.write():
        member_id = (
            int(get_member(store, member_ref)["id"]) if member_ref is not None else None
        )
        code = next_code(store, "legacies_pledges", "LPL")
        pledge_id = store.execute(
            "INSERT INTO legacies_pledges (code, supporter_name, member_id,"
            " contact_email, contact_phone, kind, estimated_cents,"
            " share_percent, asset_description, restriction_category,"
            " restriction_text, status, pledged_on, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pledged', ?, ?, ?)",
            (
                code,
                supporter_name,
                member_id,
                contact_email,
                contact_phone,
                kind,
                estimated_cents,
                share_percent,
                asset_description,
                restriction_category,
                restriction_text,
                pledged_on.isoformat(),
                _optional_text(notes, what="notes", max_len=500),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "legacies.pledge.add",
            "legacies_pledges",
            pledge_id,
            {"code": code, "kind": kind, "restriction": restriction_category},
        )
        return _pledge_view(_pledge_row(store, pledge_id), on)


def confirm_pledge(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    confirmed_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    confirmed_on = confirmed_on or on
    _check_not_future("confirmed_on", confirmed_on, on)
    with store.write():
        row = get_pledge(store, ref)
        check_transition(
            "legacy pledge", str(row["status"]), "confirmed", PLEDGE_STATUSES
        )
        if confirmed_on.isoformat() < str(row["pledged_on"]):
            raise ValidationError("a pledge cannot be confirmed before it is made")
        store.execute(
            "UPDATE legacies_pledges SET status = 'confirmed', confirmed_on = ?"
            " WHERE id = ?",
            (confirmed_on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "legacies.pledge.confirm",
            "legacies_pledges",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _pledge_view(_pledge_row(store, int(row["id"])), on)


def withdraw_pledge(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    withdrawn_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="withdrawal reason", max_len=500)
    on = on or date.today()
    withdrawn_on = withdrawn_on or on
    _check_not_future("withdrawn_on", withdrawn_on, on)
    with store.write():
        row = get_pledge(store, ref)
        check_transition(
            "legacy pledge", str(row["status"]), "withdrawn", PLEDGE_STATUSES
        )
        if withdrawn_on.isoformat() < str(row["pledged_on"]):
            raise ValidationError("a pledge cannot be withdrawn before it is made")
        store.execute(
            "UPDATE legacies_pledges SET status = 'withdrawn', withdrawn_on = ?,"
            " withdrawn_reason = ? WHERE id = ?",
            (withdrawn_on.isoformat(), reason, row["id"]),
        )
        store.audit(
            actor,
            "legacies.pledge.withdraw",
            "legacies_pledges",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _pledge_view(_pledge_row(store, int(row["id"])), on)


def revise_pledge(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    estimated_cents: int | None = None,
    share_percent: int | None = None,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Re-estimate a live pledge; the reason is part of the record."""
    actor = require_actor(actor)
    reason = require_text(reason, what="revision reason", max_len=500)
    if estimated_cents is None and share_percent is None:
        raise ValidationError("revise the estimated value, the share, or both")
    on = on or date.today()
    with store.write():
        row = get_pledge(store, ref)
        if row["status"] not in ("pledged", "confirmed"):
            raise ConflictError(
                f"pledge {row['code']} is {row['status']}; it cannot be revised"
            )
        new_estimate = (
            int(row["estimated_cents"]) if estimated_cents is None else estimated_cents
        )
        new_share = row["share_percent"] if share_percent is None else share_percent
        if share_percent is not None and row["kind"] != "residuary_share":
            raise ValidationError(
                f"a {row['kind']} pledge has no residuary share to revise"
            )
        new_estimate, new_share, _, _ = _check_terms(
            str(row["kind"]),
            new_estimate,
            new_share,
            str(row["asset_description"]),
            str(row["restriction_category"]),
            str(row["restriction_text"]),
            amount_what="estimated value",
        )
        if (
            new_estimate == int(row["estimated_cents"])
            and new_share == row["share_percent"]
        ):
            raise ValidationError("the revision changes nothing")
        store.execute(
            "UPDATE legacies_pledges SET estimated_cents = ?, share_percent = ?"
            " WHERE id = ?",
            (new_estimate, new_share, row["id"]),
        )
        store.audit(
            actor,
            "legacies.pledge.revise",
            "legacies_pledges",
            int(row["id"]),
            {
                "code": row["code"],
                "old_estimated_cents": row["estimated_cents"],
                "new_estimated_cents": new_estimate,
                "old_share_percent": row["share_percent"],
                "new_share_percent": new_share,
                "reason": reason,
            },
        )
        return _pledge_view(_pledge_row(store, int(row["id"])), on)


def list_pledges(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    restriction_category: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        require_choice(status, tuple(PLEDGE_STATUSES), "status")
        clauses.append("p.status = ?")
        params.append(status)
    if kind is not None:
        require_choice(kind, LEGACY_KINDS, "kind")
        clauses.append("p.kind = ?")
        params.append(kind)
    if restriction_category is not None:
        require_choice(restriction_category, RESTRICTIONS, "restriction_category")
        clauses.append("p.restriction_category = ?")
        params.append(restriction_category)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        "SELECT p.*, m.code AS member_code FROM legacies_pledges p"  # noqa: S608
        f" LEFT JOIN members m ON m.id = p.member_id{where}"
        " ORDER BY p.pledged_on, p.code",
        tuple(params),
    )
    return [_pledge_view(row, on) for row in rows]


def show_pledge(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    row = get_pledge(store, ref)
    view = _pledge_view(_pledge_row(store, int(row["id"])), on)
    estate = store.one(
        "SELECT code, status FROM legacies_estates WHERE pledge_id = ?", (row["id"],)
    )
    view["estate"] = estate["code"] if estate else None
    view["estate_status"] = estate["status"] if estate else None
    return view


# ---------------------------------------------------------------- estates


def _sum_cents(store: Store, sql: str, params: tuple[Any, ...]) -> int:
    row = store.one(sql, params)
    return int(row["total"]) if row else 0


def _estate_totals(store: Store, estate_id: int) -> dict[str, int]:
    """Every derived money figure for an estate, from the ledgers."""
    received = _sum_cents(
        store,
        "SELECT COALESCE(SUM(amount_cents), 0) AS total"
        " FROM legacies_receipts WHERE estate_id = ?",
        (estate_id,),
    )
    interim = _sum_cents(
        store,
        "SELECT COALESCE(SUM(amount_cents), 0) AS total"
        " FROM legacies_receipts WHERE estate_id = ? AND interim = 1",
        (estate_id,),
    )
    costs = _sum_cents(
        store,
        "SELECT COALESCE(SUM(amount_cents), 0) AS total"
        " FROM legacies_costs WHERE estate_id = ?",
        (estate_id,),
    )
    allocated = _sum_cents(
        store,
        "SELECT COALESCE(SUM(amount_cents), 0) AS total"
        " FROM legacies_allocations"
        " WHERE estate_id = ? AND status = 'allocated'",
        (estate_id,),
    )
    spent = _sum_cents(
        store,
        "SELECT COALESCE(SUM(s.amount_cents), 0) AS total"
        " FROM legacies_spends s"
        " JOIN legacies_allocations a ON a.id = s.allocation_id"
        " WHERE a.estate_id = ? AND a.status = 'allocated'",
        (estate_id,),
    )
    net = received - costs
    return {
        "received_cents": received,
        "interim_received_cents": interim,
        "costs_cents": costs,
        "net_received_cents": net,
        "allocated_cents": allocated,
        "spent_cents": spent,
        "unspent_allocated_cents": allocated - spent,
        "unallocated_cents": net - allocated,
    }


def _estate_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    totals = _estate_totals(store, int(row["id"]))
    expected = int(row["expected_cents"])
    final = row["final_entitlement_cents"]
    basis = int(final) if final is not None else expected
    status_since = date.fromisoformat(str(row["status_since"]))
    days_in_status = (on - status_since).days
    pledge_code = None
    if row["pledge_id"] is not None:
        pledge_code = get_pledge(store, int(row["pledge_id"]))["code"]
    return {
        "id": row["id"],
        "code": row["code"],
        "deceased_name": row["deceased_name"],
        "pledge": pledge_code,
        "date_of_death": row["date_of_death"],
        "notified_on": row["notified_on"],
        "executor_name": row["executor_name"],
        "executor_firm": row["executor_firm"],
        "solicitor_name": row["solicitor_name"],
        "solicitor_firm": row["solicitor_firm"],
        "kind": row["kind"],
        "share_percent": row["share_percent"],
        "asset_description": row["asset_description"],
        "restriction_category": row["restriction_category"],
        "restriction_text": row["restriction_text"],
        "restricted": row["restriction_category"] != "unrestricted",
        "expected_cents": expected,
        "expected": format_money(expected),
        "final_entitlement_cents": final,
        "status": row["status"],
        "status_since": row["status_since"],
        "days_in_status": days_in_status,
        "probate_applied_on": row["probate_applied_on"],
        "probate_granted_on": row["probate_granted_on"],
        "contested_from": row["contested_from"],
        "contested_on": row["contested_on"],
        "contest_reason": row["contest_reason"],
        "acknowledged_on": row["acknowledged_on"],
        "acknowledgement_method": row["acknowledgement_method"],
        "acknowledgement_due": (
            row["acknowledged_on"] is None
            and row["status"] != "closed"
            and (on - date.fromisoformat(str(row["notified_on"]))).days
            > ACKNOWLEDGE_DUE_DAYS
        ),
        "closed_on": row["closed_on"],
        "close_reason": row["close_reason"],
        "written_off_cents": row["written_off_cents"],
        **totals,
        "received": format_money(totals["received_cents"]),
        "outstanding_cents": max(0, basis - totals["received_cents"]),
        "percent_received": (
            round(100.0 * totals["received_cents"] / basis, 1) if basis else 0.0
        ),
        "stale_in_probate": (
            row["status"] == "probate" and days_in_status > STALE_PROBATE_DAYS
        ),
        "stale_notified": (
            row["status"] == "notified" and days_in_status > STALE_NOTIFIED_DAYS
        ),
        "recognition_eligible": [
            kind
            for kind, threshold in RECOGNITION_THRESHOLDS_CENTS.items()
            if totals["received_cents"] >= threshold
        ],
        "notes": row["notes"],
    }


def open_estate(
    store: Store,
    actor: str | None,
    *,
    deceased_name: str = "",
    pledge_ref: Ref | None = None,
    date_of_death: date,
    notified_on: date | None = None,
    executor_name: str,
    executor_firm: str = "",
    solicitor_name: str = "",
    solicitor_firm: str = "",
    kind: str | None = None,
    expected_cents: int | None = None,
    share_percent: int | None = None,
    asset_description: str = "",
    restriction_category: str | None = None,
    restriction_text: str = "",
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Open an estate on notification of a death.

    With a pledge linked, the pledge matures and its kind, share,
    asset, restriction and estimate are inherited unless the will
    states otherwise; a stated kind that contradicts the pledge is
    refused, because one of the two records is wrong and a human
    must sort it out rather than the book quietly forking.
    """
    actor = require_actor(actor)
    executor_name = require_text(executor_name, what="executor name", max_len=120)
    executor_firm = _optional_text(executor_firm, what="executor firm", max_len=120)
    solicitor_name = _optional_text(solicitor_name, what="solicitor name", max_len=120)
    solicitor_firm = _optional_text(solicitor_firm, what="solicitor firm", max_len=120)
    on = on or date.today()
    notified_on = notified_on or on
    _check_not_future("date_of_death", date_of_death, on)
    _check_not_future("notified_on", notified_on, on)
    if notified_on < date_of_death:
        raise ValidationError("an estate cannot be notified before the death")
    with store.write():
        pledge = get_pledge(store, pledge_ref) if pledge_ref is not None else None
        if pledge is not None:
            if pledge["status"] not in ("pledged", "confirmed"):
                raise ConflictError(
                    f"pledge {pledge['code']} is {pledge['status']};"
                    " no estate can mature it"
                )
            if kind is not None and kind != pledge["kind"]:
                raise ConflictError(
                    f"the will states a {kind} legacy but pledge"
                    f" {pledge['code']} is {pledge['kind']}; reconcile"
                    " the records before opening the estate"
                )
            kind = str(pledge["kind"])
            if expected_cents is None:
                expected_cents = int(pledge["estimated_cents"])
            if share_percent is None:
                share_percent = pledge["share_percent"]
            if not asset_description:
                asset_description = str(pledge["asset_description"])
            if restriction_category is None:
                restriction_category = str(pledge["restriction_category"])
                restriction_text = restriction_text or str(pledge["restriction_text"])
            if not deceased_name.strip():
                deceased_name = str(pledge["supporter_name"])
        if kind is None:
            raise ValidationError("an estate needs a legacy kind")
        deceased_name = require_text(deceased_name, what="deceased name", max_len=120)
        restriction_category = restriction_category or "unrestricted"
        expected_cents, share_percent, asset_description, restriction_text = (
            _check_terms(
                kind,
                0 if expected_cents is None else expected_cents,
                share_percent,
                asset_description,
                restriction_category,
                restriction_text,
                amount_what="expected value",
            )
        )
        code = next_code(store, "legacies_estates", "LES")
        estate_id = store.execute(
            "INSERT INTO legacies_estates (code, deceased_name, pledge_id,"
            " date_of_death, notified_on, executor_name, executor_firm,"
            " solicitor_name, solicitor_firm, kind, share_percent,"
            " asset_description, restriction_category, restriction_text,"
            " expected_cents, status, status_since, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " 'notified', ?, ?, ?)",
            (
                code,
                deceased_name,
                int(pledge["id"]) if pledge else None,
                date_of_death.isoformat(),
                notified_on.isoformat(),
                executor_name,
                executor_firm,
                solicitor_name,
                solicitor_firm,
                kind,
                share_percent,
                asset_description,
                restriction_category,
                restriction_text,
                expected_cents,
                notified_on.isoformat(),
                _optional_text(notes, what="notes", max_len=500),
                now_iso(),
            ),
        )
        if pledge is not None:
            store.execute(
                "UPDATE legacies_pledges SET status = 'matured', matured_on = ?"
                " WHERE id = ?",
                (notified_on.isoformat(), pledge["id"]),
            )
        store.audit(
            actor,
            "legacies.estate.open",
            "legacies_estates",
            estate_id,
            {
                "code": code,
                "pledge": pledge["code"] if pledge else None,
                "kind": kind,
                "expected_cents": expected_cents,
            },
        )
        return _estate_view(store, get_estate(store, estate_id), on)


def _move_estate(
    store: Store,
    actor: str,
    row: dict[str, Any],
    target: str,
    on: date,
    extra_sql: str = "",
    extra_params: tuple[Any, ...] = (),
) -> dict[str, Any]:
    check_transition("estate", str(row["status"]), target, ESTATE_STATUSES)
    store.execute(
        f"UPDATE legacies_estates SET status = ?, status_since = ?{extra_sql}"  # noqa: S608
        " WHERE id = ?",
        (target, on.isoformat(), *extra_params, row["id"]),
    )
    store.audit(
        actor,
        f"legacies.estate.{target}",
        "legacies_estates",
        int(row["id"]),
        {"code": row["code"], "from": row["status"]},
    )
    return _estate_view(store, get_estate(store, int(row["id"])), on)


def apply_probate(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    applied_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    applied_on = applied_on or on
    _check_not_future("applied_on", applied_on, on)
    with store.write():
        row = get_estate(store, ref)
        if applied_on.isoformat() < str(row["date_of_death"]):
            raise ValidationError("probate cannot be applied for before the death")
        if applied_on.isoformat() < str(row["notified_on"]):
            raise ValidationError("probate cannot be applied for before notification")
        return _move_estate(
            store,
            actor,
            row,
            "probate",
            applied_on,
            ", probate_applied_on = ?",
            (applied_on.isoformat(),),
        )


def grant_probate(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    granted_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Record the grant; the estate is then being administered."""
    actor = require_actor(actor)
    on = on or date.today()
    granted_on = granted_on or on
    _check_not_future("granted_on", granted_on, on)
    with store.write():
        row = get_estate(store, ref)
        if granted_on.isoformat() < str(row["date_of_death"]):
            raise ValidationError("the grant of probate cannot precede the death")
        if row["probate_applied_on"] and granted_on.isoformat() < str(
            row["probate_applied_on"]
        ):
            raise ValidationError("the grant cannot precede the application")
        return _move_estate(
            store,
            actor,
            row,
            "administering",
            granted_on,
            ", probate_granted_on = ?",
            (granted_on.isoformat(),),
        )


def begin_distributing(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_estate(store, ref)
        totals = _estate_totals(store, int(row["id"]))
        if row["status"] == "administering" and totals["received_cents"] <= 0:
            raise ConflictError(
                f"estate {row['code']} has received nothing; there is"
                " nothing to distribute yet"
            )
        return _move_estate(store, actor, row, "distributing", on)


def contest_estate(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    contested_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="contest reason", max_len=500)
    on = on or date.today()
    contested_on = contested_on or on
    _check_not_future("contested_on", contested_on, on)
    with store.write():
        row = get_estate(store, ref)
        if contested_on.isoformat() < str(row["notified_on"]):
            raise ValidationError("an estate cannot be contested before notification")
        return _move_estate(
            store,
            actor,
            row,
            "contested",
            contested_on,
            ", contested_from = ?, contested_on = ?, contest_reason = ?",
            (row["status"], contested_on.isoformat(), reason),
        )


def resolve_contest(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    resolution: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Return a contested estate to exactly where it was contested from."""
    actor = require_actor(actor)
    resolution = require_text(resolution, what="contest resolution", max_len=500)
    on = on or date.today()
    with store.write():
        row = get_estate(store, ref)
        if row["status"] != "contested":
            raise ConflictError(f"estate {row['code']} is not contested")
        if on.isoformat() < str(row["contested_on"]):
            raise ValidationError("a contest cannot be resolved before it begins")
        target = str(row["contested_from"])
        view = _move_estate(
            store,
            actor,
            row,
            target,
            on,
            ", contested_from = NULL, contested_on = NULL, contest_reason = ''",
        )
        store.audit(
            actor,
            "legacies.estate.contest_resolved",
            "legacies_estates",
            int(row["id"]),
            {"code": row["code"], "returned_to": target, "resolution": resolution},
        )
        return view


def revise_expected(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    expected_cents: int,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="revision reason", max_len=500)
    on = on or date.today()
    with store.write():
        row = get_estate(store, ref)
        if row["status"] == "closed":
            raise ConflictError(f"estate {row['code']} is closed")
        if row["final_entitlement_cents"] is not None:
            raise ConflictError(
                "the final entitlement is stated; the estimate no longer"
                " moves -- the entitlement is the figure that matters"
            )
        expected_cents, _, _, _ = _check_terms(
            str(row["kind"]),
            expected_cents,
            row["share_percent"],
            str(row["asset_description"]),
            str(row["restriction_category"]),
            str(row["restriction_text"]),
            amount_what="expected value",
        )
        totals = _estate_totals(store, int(row["id"]))
        if expected_cents < totals["received_cents"]:
            raise ValidationError(
                "the expected value cannot be revised below what has"
                f" already been received ({format_money(totals['received_cents'])})"
            )
        if expected_cents == int(row["expected_cents"]):
            raise ValidationError("the revision changes nothing")
        store.execute(
            "UPDATE legacies_estates SET expected_cents = ? WHERE id = ?",
            (expected_cents, row["id"]),
        )
        store.audit(
            actor,
            "legacies.estate.revise_expected",
            "legacies_estates",
            int(row["id"]),
            {
                "code": row["code"],
                "old_expected_cents": row["expected_cents"],
                "new_expected_cents": expected_cents,
                "reason": reason,
            },
        )
        return _estate_view(store, get_estate(store, int(row["id"])), on)


def set_final_entitlement(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    final_entitlement_cents: int,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """State the executors' final figure: a ceiling on receipts.

    May be restated (executors revise estate accounts) but never
    below what has already been received, and a restatement needs
    its reason on the record.
    """
    actor = require_actor(actor)
    on = on or date.today()
    final_entitlement_cents = require_int_range(
        final_entitlement_cents,
        what="final_entitlement_cents",
        low=0,
        high=MAX_MONEY_CENTS,
    )
    with store.write():
        row = get_estate(store, ref)
        effective = (
            str(row["contested_from"])
            if row["status"] == "contested"
            else row["status"]
        )
        if effective not in ("administering", "distributing"):
            raise ConflictError(
                f"estate {row['code']} is {row['status']}; a final"
                " entitlement is stated once probate is granted"
            )
        totals = _estate_totals(store, int(row["id"]))
        if final_entitlement_cents < totals["received_cents"]:
            raise ValidationError(
                "the final entitlement cannot be below what has already"
                f" been received ({format_money(totals['received_cents'])})"
            )
        if row["final_entitlement_cents"] is not None:
            if final_entitlement_cents == int(row["final_entitlement_cents"]):
                raise ValidationError("the final entitlement is already that figure")
            reason = require_text(reason, what="restatement reason", max_len=500)
        store.execute(
            "UPDATE legacies_estates SET final_entitlement_cents = ? WHERE id = ?",
            (final_entitlement_cents, row["id"]),
        )
        store.audit(
            actor,
            "legacies.estate.final_entitlement",
            "legacies_estates",
            int(row["id"]),
            {
                "code": row["code"],
                "old_final_entitlement_cents": row["final_entitlement_cents"],
                "new_final_entitlement_cents": final_entitlement_cents,
                "reason": reason.strip()[:500],
            },
        )
        return _estate_view(store, get_estate(store, int(row["id"])), on)


def acknowledge_executor(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    method: str = "letter",
    acknowledged_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(method, ACKNOWLEDGEMENT_METHODS, "method")
    on = on or date.today()
    acknowledged_on = acknowledged_on or on
    _check_not_future("acknowledged_on", acknowledged_on, on)
    with store.write():
        row = get_estate(store, ref)
        if row["status"] == "closed":
            raise ConflictError(f"estate {row['code']} is closed")
        if row["acknowledged_on"] is not None:
            raise ConflictError(
                f"the executors of {row['code']} were already acknowledged"
                f" on {row['acknowledged_on']}"
            )
        if acknowledged_on.isoformat() < str(row["notified_on"]):
            raise ValidationError(
                "the executors cannot be acknowledged before notification"
            )
        store.execute(
            "UPDATE legacies_estates SET acknowledged_on = ?,"
            " acknowledgement_method = ? WHERE id = ?",
            (acknowledged_on.isoformat(), method, row["id"]),
        )
        store.audit(
            actor,
            "legacies.estate.acknowledge",
            "legacies_estates",
            int(row["id"]),
            {"code": row["code"], "method": method},
        )
        return _estate_view(store, get_estate(store, int(row["id"])), on)


def close_estate(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Close a reconciled estate: entitlement in full, all allocated."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_estate(store, ref)
        if row["status"] == "contested":
            raise ConflictError(
                f"estate {row['code']} is contested; it cannot close"
                " until the contest is resolved"
            )
        check_transition("estate", str(row["status"]), "closed", ESTATE_STATUSES)
        totals = _estate_totals(store, int(row["id"]))
        final = row["final_entitlement_cents"]
        if final is None:
            raise ConflictError(
                "the final entitlement is not stated; state it (or"
                " propose a write-off of the shortfall) before closing"
            )
        if totals["received_cents"] != int(final):
            raise ConflictError(
                f"received {format_money(totals['received_cents'])} against"
                f" a final entitlement of {format_money(int(final))};"
                " the shortfall must arrive or be written off"
            )
        if totals["unallocated_cents"] != 0:
            raise ConflictError(
                f"{format_money(totals['unallocated_cents'])} is still"
                " unallocated; allocate the net balance before closing"
            )
        pending = store.one(
            "SELECT code FROM legacies_writeoffs"
            " WHERE estate_id = ? AND status = 'proposed'",
            (row["id"],),
        )
        if pending is not None:
            raise ConflictError(
                f"write-off {pending['code']} is still proposed on this estate"
            )
        return _move_estate(
            store,
            actor,
            row,
            "closed",
            on,
            ", closed_on = ?, close_reason = ?",
            (on.isoformat(), _optional_text(reason, what="close reason", max_len=500)),
        )


def list_estates(
    store: Store,
    *,
    status: str | None = None,
    restriction_category: str | None = None,
    kind: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        require_choice(status, tuple(ESTATE_STATUSES), "status")
        clauses.append("status = ?")
        params.append(status)
    if restriction_category is not None:
        require_choice(restriction_category, RESTRICTIONS, "restriction_category")
        clauses.append("restriction_category = ?")
        params.append(restriction_category)
    if kind is not None:
        require_choice(kind, LEGACY_KINDS, "kind")
        clauses.append("kind = ?")
        params.append(kind)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM legacies_estates{where}"  # noqa: S608
        " ORDER BY notified_on, code",
        tuple(params),
    )
    return [_estate_view(store, row, on) for row in rows]


# ---------------------------------------------------------- receipts/costs


def _effective_status(row: dict[str, Any]) -> str:
    """Where a contested estate really sits in the pipeline."""
    if row["status"] == "contested":
        return str(row["contested_from"])
    return str(row["status"])


def _receipt_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    estate = get_estate(store, int(row["estate_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "estate": estate["code"],
        "deceased_name": estate["deceased_name"],
        "received_on": row["received_on"],
        "amount_cents": row["amount_cents"],
        "amount": format_money(int(row["amount_cents"])),
        "method": row["method"],
        "interim": bool(row["interim"]),
        "reference": row["reference"],
        "notes": row["notes"],
    }


def record_receipt(
    store: Store,
    actor: str | None,
    estate_ref: Ref,
    *,
    amount_cents: int,
    method: str = "transfer",
    interim: bool = False,
    received_on: date | None = None,
    reference: str = "",
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Record an instalment received from the executors.

    Before the grant of probate only interim receipts are accepted,
    and cumulative interim money may not pass half the expected
    value.  After the grant, receipts are ordinary instalments and
    the interim flag is refused.  Either way the cumulative total
    may never pass a stated final entitlement.
    """
    actor = require_actor(actor)
    require_choice(method, RECEIPT_METHODS, "method")
    amount_cents = require_int_range(
        amount_cents, what="amount_cents", low=1, high=MAX_MONEY_CENTS
    )
    on = on or date.today()
    received_on = received_on or on
    _check_not_future("received_on", received_on, on)
    with store.write():
        estate = get_estate(store, estate_ref)
        if estate["status"] == "closed":
            raise ConflictError(f"estate {estate['code']} is closed")
        if received_on.isoformat() < str(estate["date_of_death"]):
            raise ValidationError("a receipt cannot predate the death")
        if received_on.isoformat() < str(estate["notified_on"]):
            raise ValidationError("a receipt cannot predate notification")
        totals = _estate_totals(store, int(estate["id"]))
        effective = _effective_status(estate)
        if effective in ("notified", "probate"):
            if not interim:
                raise ConflictError(
                    "probate is not yet granted; only an interim receipt"
                    " can be recorded, flagged as interim"
                )
            expected = int(estate["expected_cents"])
            if expected <= 0:
                raise ConflictError(
                    "no expected value is on record, so the interim cap"
                    " cannot be judged; revise the expected value first"
                )
            cap = expected * INTERIM_CAP_PERCENT // 100
            if totals["interim_received_cents"] + amount_cents > cap:
                raise ConflictError(
                    f"interim receipts would pass {INTERIM_CAP_PERCENT}%"
                    f" of the expected {format_money(expected)}"
                    f" (cap {format_money(cap)}, already received"
                    f" {format_money(totals['interim_received_cents'])})"
                )
        elif interim:
            raise ValidationError(
                "probate is granted; this is an ordinary instalment,"
                " not an interim receipt"
            )
        final = estate["final_entitlement_cents"]
        if final is not None and totals["received_cents"] + amount_cents > int(final):
            raise ConflictError(
                f"receipts would pass the final entitlement of"
                f" {format_money(int(final))} (already received"
                f" {format_money(totals['received_cents'])})"
            )
        code = next_code(store, "legacies_receipts", "LRE")
        receipt_id = store.execute(
            "INSERT INTO legacies_receipts (code, estate_id, received_on,"
            " amount_cents, method, interim, reference, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                estate["id"],
                received_on.isoformat(),
                amount_cents,
                method,
                1 if interim else 0,
                _optional_text(reference, what="reference", max_len=120),
                _optional_text(notes, what="notes", max_len=500),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "legacies.receipt.record",
            "legacies_receipts",
            receipt_id,
            {"code": code, "estate": estate["code"], "amount_cents": amount_cents},
        )
        return _receipt_view(store, get_receipt(store, receipt_id))


def list_receipts(
    store: Store,
    *,
    estate_ref: Ref | None = None,
    interim_only: bool = False,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if estate_ref is not None:
        clauses.append("estate_id = ?")
        params.append(int(get_estate(store, estate_ref)["id"]))
    if interim_only:
        clauses.append("interim = 1")
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM legacies_receipts{where}"  # noqa: S608
        " ORDER BY received_on, code",
        tuple(params),
    )
    return [_receipt_view(store, row) for row in rows]


def _cost_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    estate = get_estate(store, int(row["estate_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "estate": estate["code"],
        "kind": row["kind"],
        "incurred_on": row["incurred_on"],
        "amount_cents": row["amount_cents"],
        "amount": format_money(int(row["amount_cents"])),
        "payee": row["payee"],
        "reference": row["reference"],
        "notes": row["notes"],
    }


def record_cost(
    store: Store,
    actor: str | None,
    estate_ref: Ref,
    *,
    kind: str,
    amount_cents: int,
    payee: str = "",
    incurred_on: date | None = None,
    reference: str = "",
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Record a legal/administration cost against the estate.

    Costs reduce the net received balance.  Two sanity gates: the
    cumulative costs may not pass the greater of money received and
    money expected (a cost larger than the whole legacy is a data
    error until proved otherwise), and a cost may not eat money
    already allocated to a purpose.
    """
    actor = require_actor(actor)
    require_choice(kind, COST_KINDS, "kind")
    amount_cents = require_int_range(
        amount_cents, what="amount_cents", low=1, high=MAX_MONEY_CENTS
    )
    on = on or date.today()
    incurred_on = incurred_on or on
    _check_not_future("incurred_on", incurred_on, on)
    with store.write():
        estate = get_estate(store, estate_ref)
        if estate["status"] == "closed":
            raise ConflictError(f"estate {estate['code']} is closed")
        if incurred_on.isoformat() < str(estate["date_of_death"]):
            raise ValidationError("a cost cannot predate the death")
        totals = _estate_totals(store, int(estate["id"]))
        basis = max(
            totals["received_cents"],
            int(estate["expected_cents"]),
            int(estate["final_entitlement_cents"] or 0),
        )
        if totals["costs_cents"] + amount_cents > basis:
            raise ConflictError(
                f"cumulative costs would pass {format_money(basis)}, the"
                " greater of money received and money expected; check"
                " the figure or revise the expected value first"
            )
        # Costs ahead of receipts are normal (the solicitor bills
        # before the executors pay); eating allocated money is not.
        if totals["allocated_cents"] > 0 and amount_cents > totals["unallocated_cents"]:
            raise ConflictError(
                f"this cost would eat money already allocated"
                f" (unallocated balance"
                f" {format_money(totals['unallocated_cents'])}); release"
                " an allocation first"
            )
        code = next_code(store, "legacies_costs", "LCO")
        cost_id = store.execute(
            "INSERT INTO legacies_costs (code, estate_id, kind, incurred_on,"
            " amount_cents, payee, reference, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                estate["id"],
                kind,
                incurred_on.isoformat(),
                amount_cents,
                _optional_text(payee, what="payee", max_len=120),
                _optional_text(reference, what="reference", max_len=120),
                _optional_text(notes, what="notes", max_len=500),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "legacies.cost.record",
            "legacies_costs",
            cost_id,
            {"code": code, "estate": estate["code"], "kind": kind},
        )
        row = store.one("SELECT * FROM legacies_costs WHERE id = ?", (cost_id,))
        assert row is not None  # noqa: S101 - just inserted
        return _cost_view(store, row)


def list_costs(
    store: Store, *, estate_ref: Ref | None = None, kind: str | None = None
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if estate_ref is not None:
        clauses.append("estate_id = ?")
        params.append(int(get_estate(store, estate_ref)["id"]))
    if kind is not None:
        require_choice(kind, COST_KINDS, "kind")
        clauses.append("kind = ?")
        params.append(kind)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM legacies_costs{where} ORDER BY incurred_on, code",  # noqa: S608
        tuple(params),
    )
    return [_cost_view(store, row) for row in rows]


# ------------------------------------------------------------- allocations


def _allocation_spent_cents(store: Store, allocation_id: int) -> int:
    return _sum_cents(
        store,
        "SELECT COALESCE(SUM(amount_cents), 0) AS total"
        " FROM legacies_spends WHERE allocation_id = ?",
        (allocation_id,),
    )


def _allocation_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    estate = get_estate(store, int(row["estate_id"]))
    spent = _allocation_spent_cents(store, int(row["id"]))
    amount = int(row["amount_cents"])
    if row["status"] == "released":
        effective = "released"
    elif spent >= amount:
        effective = "spent"
    elif spent > 0:
        effective = "partially_spent"
    else:
        effective = "allocated"
    appeal_code = None
    if row["appeal_id"] is not None:
        appeal_code = get_appeal(store, int(row["appeal_id"]))["code"]
    budget_code = None
    if row["budget_id"] is not None:
        budget_code = get_budget(store, int(row["budget_id"]))["code"]
    return {
        "id": row["id"],
        "code": row["code"],
        "estate": estate["code"],
        "deceased_name": estate["deceased_name"],
        "purpose_name": row["purpose_name"],
        "category": row["category"],
        "amount_cents": amount,
        "amount": format_money(amount),
        "spent_cents": spent,
        "remaining_cents": amount - spent if row["status"] != "released" else 0,
        "appeal": appeal_code,
        "budget": budget_code,
        "cost_centre": row["cost_centre"],
        "status": effective,
        "allocated_on": row["allocated_on"],
        "released_on": row["released_on"],
        "release_reason": row["release_reason"],
        "notes": row["notes"],
    }


def allocate(
    store: Store,
    actor: str | None,
    estate_ref: Ref,
    *,
    purpose_name: str,
    category: str,
    amount_cents: int,
    appeal_ref: Ref | None = None,
    budget_ref: Ref | None = None,
    cost_centre: str | None = None,
    allocated_on: date | None = None,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Allocate net received money to a named purpose.

    Only a distributing estate allocates -- a contested estate
    distributes nothing until the contest resolves.  The amount may
    not pass the derived unallocated balance (received, less costs,
    less live allocations).  A restricted estate allocates only to
    its own category.  A named appeal must be live and for the same
    purpose; a named budget must be approved, and a named cost
    centre must carry a real expenditure line in that budget.
    """
    actor = require_actor(actor)
    purpose_name = require_text(purpose_name, what="purpose name", max_len=160)
    require_choice(category, FUND_CATEGORIES, "category")
    amount_cents = require_int_range(
        amount_cents, what="amount_cents", low=1, high=MAX_MONEY_CENTS
    )
    if cost_centre is not None:
        require_choice(cost_centre, COST_CENTRES, "cost_centre")
        if budget_ref is None:
            raise ValidationError("a cost centre only means anything with a budget")
    on = on or date.today()
    allocated_on = allocated_on or on
    _check_not_future("allocated_on", allocated_on, on)
    with store.write():
        estate = get_estate(store, estate_ref)
        if estate["status"] == "contested":
            raise ConflictError(
                f"estate {estate['code']} is contested; nothing is"
                " distributed until the contest is resolved"
            )
        if estate["status"] != "distributing":
            raise ConflictError(
                f"estate {estate['code']} is {estate['status']}; money is"
                " allocated once the estate is distributing"
            )
        if allocated_on.isoformat() < str(estate["probate_granted_on"]):
            raise ValidationError("an allocation cannot predate the grant")
        restriction = str(estate["restriction_category"])
        if restriction != "unrestricted" and category != restriction:
            raise ConflictError(
                f"this legacy is restricted to {restriction}"
                f" ({estate['restriction_text']}); it cannot be"
                f" allocated to {category}"
            )
        appeal_id = None
        if appeal_ref is not None:
            appeal = get_appeal(store, appeal_ref)
            if appeal["status"] not in ("draft", "open"):
                raise ConflictError(
                    f"appeal {appeal['code']} is {appeal['status']}; legacy"
                    " money goes to a live appeal"
                )
            appeal_category = APPEAL_PURPOSE_CATEGORY[str(appeal["purpose"])]
            if appeal_category != "general" and appeal_category != category:
                raise ConflictError(
                    f"appeal {appeal['code']} is for {appeal['purpose']};"
                    f" it cannot take a {category} allocation"
                )
            appeal_id = int(appeal["id"])
        budget_id = None
        if budget_ref is not None:
            budget = get_budget(store, budget_ref)
            if budget["status"] != "approved":
                raise ConflictError(
                    f"budget {budget['code']} is {budget['status']}; legacy"
                    " money is allocated against an approved budget"
                )
            if cost_centre is not None:
                line = store.one(
                    "SELECT id FROM budget_lines WHERE budget_id = ?"
                    " AND cost_centre = ? AND kind = 'expenditure'",
                    (budget["id"], cost_centre),
                )
                if line is None:
                    raise ConflictError(
                        f"budget {budget['code']} has no {cost_centre}"
                        " expenditure line to allocate against"
                    )
            budget_id = int(budget["id"])
        totals = _estate_totals(store, int(estate["id"]))
        if amount_cents > totals["unallocated_cents"]:
            raise ConflictError(
                f"only {format_money(totals['unallocated_cents'])} is"
                " received, net of costs, and unallocated; an allocation"
                f" of {format_money(amount_cents)} passes it"
            )
        code = next_code(store, "legacies_allocations", "LAL")
        allocation_id = store.execute(
            "INSERT INTO legacies_allocations (code, estate_id, purpose_name,"
            " category, amount_cents, appeal_id, budget_id, cost_centre,"
            " status, allocated_on, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'allocated', ?, ?, ?)",
            (
                code,
                estate["id"],
                purpose_name,
                category,
                amount_cents,
                appeal_id,
                budget_id,
                cost_centre,
                allocated_on.isoformat(),
                _optional_text(notes, what="notes", max_len=500),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "legacies.allocation.add",
            "legacies_allocations",
            allocation_id,
            {"code": code, "estate": estate["code"], "category": category},
        )
        return _allocation_view(store, get_allocation(store, allocation_id))


def release_allocation(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    released_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Release an unspent allocation back to the estate balance."""
    actor = require_actor(actor)
    reason = require_text(reason, what="release reason", max_len=500)
    on = on or date.today()
    released_on = released_on or on
    _check_not_future("released_on", released_on, on)
    with store.write():
        row = get_allocation(store, ref)
        if row["status"] == "released":
            raise ConflictError(f"allocation {row['code']} is already released")
        estate = get_estate(store, int(row["estate_id"]))
        if estate["status"] == "closed":
            raise ConflictError(
                "the estate is closed and reconciled; its allocations"
                " cannot be released"
            )
        spent = _allocation_spent_cents(store, int(row["id"]))
        if spent > 0:
            raise ConflictError(
                f"{format_money(spent)} of allocation {row['code']} is"
                " already spent; only an unspent allocation is released"
            )
        if released_on.isoformat() < str(row["allocated_on"]):
            raise ValidationError("an allocation cannot be released before it is made")
        store.execute(
            "UPDATE legacies_allocations SET status = 'released',"
            " released_on = ?, release_reason = ? WHERE id = ?",
            (released_on.isoformat(), reason, row["id"]),
        )
        store.audit(
            actor,
            "legacies.allocation.release",
            "legacies_allocations",
            int(row["id"]),
            {"code": row["code"], "estate": estate["code"], "reason": reason},
        )
        return _allocation_view(store, get_allocation(store, int(row["id"])))


def _spend_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    allocation = get_allocation(store, int(row["allocation_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "allocation": allocation["code"],
        "purpose_name": allocation["purpose_name"],
        "spent_on": row["spent_on"],
        "amount_cents": row["amount_cents"],
        "amount": format_money(int(row["amount_cents"])),
        "payee": row["payee"],
        "description": row["description"],
        "reference": row["reference"],
    }


def record_spend(
    store: Store,
    actor: str | None,
    allocation_ref: Ref,
    *,
    amount_cents: int,
    description: str,
    payee: str = "",
    spent_on: date | None = None,
    reference: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Draw an allocation down; spending may continue after the
    estate closes, because the money was allocated before it did."""
    actor = require_actor(actor)
    description = require_text(description, what="spend description", max_len=300)
    amount_cents = require_int_range(
        amount_cents, what="amount_cents", low=1, high=MAX_MONEY_CENTS
    )
    on = on or date.today()
    spent_on = spent_on or on
    _check_not_future("spent_on", spent_on, on)
    with store.write():
        allocation = get_allocation(store, allocation_ref)
        if allocation["status"] == "released":
            raise ConflictError(
                f"allocation {allocation['code']} was released; it cannot be spent"
            )
        if spent_on.isoformat() < str(allocation["allocated_on"]):
            raise ValidationError("spending cannot predate the allocation")
        spent = _allocation_spent_cents(store, int(allocation["id"]))
        remaining = int(allocation["amount_cents"]) - spent
        if amount_cents > remaining:
            raise ConflictError(
                f"only {format_money(remaining)} remains on allocation"
                f" {allocation['code']}; a spend of"
                f" {format_money(amount_cents)} would overspend it"
            )
        code = next_code(store, "legacies_spends", "LSP")
        spend_id = store.execute(
            "INSERT INTO legacies_spends (code, allocation_id, spent_on,"
            " amount_cents, payee, description, reference, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                allocation["id"],
                spent_on.isoformat(),
                amount_cents,
                _optional_text(payee, what="payee", max_len=120),
                description,
                _optional_text(reference, what="reference", max_len=120),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "legacies.spend.record",
            "legacies_spends",
            spend_id,
            {"code": code, "allocation": allocation["code"]},
        )
        row = store.one("SELECT * FROM legacies_spends WHERE id = ?", (spend_id,))
        assert row is not None  # noqa: S101 - just inserted
        return _spend_view(store, row)


def list_allocations(
    store: Store,
    *,
    estate_ref: Ref | None = None,
    category: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if estate_ref is not None:
        clauses.append("estate_id = ?")
        params.append(int(get_estate(store, estate_ref)["id"]))
    if category is not None:
        require_choice(category, FUND_CATEGORIES, "category")
        clauses.append("category = ?")
        params.append(category)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM legacies_allocations{where}"  # noqa: S608
        " ORDER BY allocated_on, code",
        tuple(params),
    )
    views = [_allocation_view(store, row) for row in rows]
    if status is not None:
        require_choice(
            status,
            ("allocated", "partially_spent", "spent", "released"),
            "status",
        )
        views = [view for view in views if view["status"] == status]
    return views


def show_allocation(store: Store, ref: Ref) -> dict[str, Any]:
    row = get_allocation(store, ref)
    view = _allocation_view(store, row)
    view["spends"] = list_spends(store, allocation_ref=int(row["id"]))
    return view


def list_spends(
    store: Store, *, allocation_ref: Ref | None = None
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if allocation_ref is not None:
        clauses.append("allocation_id = ?")
        params.append(int(get_allocation(store, allocation_ref)["id"]))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM legacies_spends{where} ORDER BY spent_on, code",  # noqa: S608
        tuple(params),
    )
    return [_spend_view(store, row) for row in rows]


# --------------------------------------------------- recognition/write-offs


def _recognition_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    estate = get_estate(store, int(row["estate_id"]))
    totals = _estate_totals(store, int(row["estate_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "estate": estate["code"],
        "deceased_name": estate["deceased_name"],
        "kind": row["kind"],
        "threshold_cents": RECOGNITION_THRESHOLDS_CENTS[str(row["kind"])],
        "received_cents": totals["received_cents"],
        "inscription": row["inscription"],
        "location": row["location"],
        "status": row["status"],
        "recorded_on": row["recorded_on"],
        "installed_on": row["installed_on"],
        "cancel_reason": row["cancel_reason"],
    }


def record_recognition(
    store: Store,
    actor: str | None,
    estate_ref: Ref,
    *,
    kind: str,
    inscription: str,
    location: str = "",
    recorded_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Plan memorial recognition, gated on money actually received."""
    actor = require_actor(actor)
    require_choice(kind, RECOGNITION_KINDS, "kind")
    inscription = require_text(inscription, what="inscription", max_len=300)
    on = on or date.today()
    recorded_on = recorded_on or on
    _check_not_future("recorded_on", recorded_on, on)
    with store.write():
        estate = get_estate(store, estate_ref)
        if recorded_on.isoformat() < str(estate["notified_on"]):
            raise ValidationError("recognition cannot predate notification")
        totals = _estate_totals(store, int(estate["id"]))
        threshold = RECOGNITION_THRESHOLDS_CENTS[kind]
        if totals["received_cents"] < threshold:
            raise ConflictError(
                f"{kind} recognition needs {format_money(threshold)}"
                f" received; estate {estate['code']} has received"
                f" {format_money(totals['received_cents'])}"
            )
        live = store.one(
            "SELECT code FROM legacies_recognitions WHERE estate_id = ?"
            " AND kind = ? AND status IN ('planned', 'installed')",
            (estate["id"], kind),
        )
        if live is not None:
            raise ConflictError(
                f"estate {estate['code']} already has {kind} recognition"
                f" {live['code']}"
            )
        code = next_code(store, "legacies_recognitions", "LRC")
        recognition_id = store.execute(
            "INSERT INTO legacies_recognitions (code, estate_id, kind,"
            " inscription, location, status, recorded_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'planned', ?, ?)",
            (
                code,
                estate["id"],
                kind,
                inscription,
                _optional_text(location, what="location", max_len=160),
                recorded_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "legacies.recognition.record",
            "legacies_recognitions",
            recognition_id,
            {"code": code, "estate": estate["code"], "kind": kind},
        )
        return _recognition_view(store, get_recognition(store, recognition_id))


def install_recognition(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    installed_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    installed_on = installed_on or on
    _check_not_future("installed_on", installed_on, on)
    with store.write():
        row = get_recognition(store, ref)
        if row["status"] != "planned":
            raise ConflictError(f"recognition {row['code']} is {row['status']}")
        if installed_on.isoformat() < str(row["recorded_on"]):
            raise ValidationError(
                "recognition cannot be installed before it is planned"
            )
        store.execute(
            "UPDATE legacies_recognitions SET status = 'installed',"
            " installed_on = ? WHERE id = ?",
            (installed_on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "legacies.recognition.install",
            "legacies_recognitions",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _recognition_view(store, get_recognition(store, int(row["id"])))


def cancel_recognition(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="cancel reason", max_len=500)
    on = on or date.today()
    with store.write():
        row = get_recognition(store, ref)
        if row["status"] != "planned":
            raise ConflictError(
                f"recognition {row['code']} is {row['status']}; only a"
                " planned recognition is cancelled"
            )
        store.execute(
            "UPDATE legacies_recognitions SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        store.audit(
            actor,
            "legacies.recognition.cancel",
            "legacies_recognitions",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _recognition_view(store, get_recognition(store, int(row["id"])))


def list_recognitions(
    store: Store,
    *,
    estate_ref: Ref | None = None,
    status: str | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if estate_ref is not None:
        clauses.append("estate_id = ?")
        params.append(int(get_estate(store, estate_ref)["id"]))
    if status is not None:
        require_choice(status, ("planned", "installed", "cancelled"), "status")
        clauses.append("status = ?")
        params.append(status)
    if kind is not None:
        require_choice(kind, RECOGNITION_KINDS, "kind")
        clauses.append("kind = ?")
        params.append(kind)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM legacies_recognitions{where}"  # noqa: S608
        " ORDER BY recorded_on, code",
        tuple(params),
    )
    return [_recognition_view(store, row) for row in rows]


def _writeoff_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    estate = get_estate(store, int(row["estate_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "estate": estate["code"],
        "deceased_name": estate["deceased_name"],
        "estate_status": estate["status"],
        "proposer": row["proposer"],
        "amount_cents": row["amount_cents"],
        "amount": format_money(int(row["amount_cents"])),
        "reason": row["reason"],
        "status": row["status"],
        "proposed_on": row["proposed_on"],
        "approver": row["approver"],
        "decision_reason": row["decision_reason"],
        "decided_on": row["decided_on"],
    }


def _shortfall_cents(store: Store, estate: dict[str, Any]) -> int:
    totals = _estate_totals(store, int(estate["id"]))
    final = estate["final_entitlement_cents"]
    basis = int(final) if final is not None else int(estate["expected_cents"])
    return basis - totals["received_cents"]


def propose_writeoff(
    store: Store,
    actor: str | None,
    estate_ref: Ref,
    *,
    amount_cents: int | None = None,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Propose writing off the shortfall and closing the estate.

    The amount defaults to the whole shortfall against the final
    entitlement (or the expected value if no entitlement is stated)
    and may not pass it.  The net received balance must already be
    fully allocated, so approval is purely about the money that
    will never arrive.
    """
    actor = require_actor(actor)
    reason = require_text(reason, what="write-off reason", max_len=500)
    on = on or date.today()
    with store.write():
        estate = get_estate(store, estate_ref)
        if estate["status"] == "contested":
            raise ConflictError(
                f"estate {estate['code']} is contested; resolve the"
                " contest before writing anything off"
            )
        if estate["status"] not in ("administering", "distributing"):
            raise ConflictError(
                f"estate {estate['code']} is {estate['status']}; a"
                " write-off is proposed once probate is granted"
            )
        totals = _estate_totals(store, int(estate["id"]))
        if totals["unallocated_cents"] != 0:
            raise ConflictError(
                f"{format_money(totals['unallocated_cents'])} is still"
                " unallocated; allocate the net balance before proposing"
                " a write-off"
            )
        shortfall = _shortfall_cents(store, estate)
        if shortfall <= 0:
            raise ConflictError(
                "there is no shortfall to write off; the estate can be"
                " closed on reconciliation"
            )
        amount = shortfall if amount_cents is None else amount_cents
        amount = require_int_range(
            amount, what="amount_cents", low=1, high=MAX_MONEY_CENTS
        )
        if amount > shortfall:
            raise ValidationError(
                f"the shortfall is {format_money(shortfall)}; a write-off"
                " cannot pass it"
            )
        pending = store.one(
            "SELECT code FROM legacies_writeoffs"
            " WHERE estate_id = ? AND status = 'proposed'",
            (estate["id"],),
        )
        if pending is not None:
            raise ConflictError(
                f"estate {estate['code']} already has write-off"
                f" {pending['code']} proposed"
            )
        code = next_code(store, "legacies_writeoffs", "LWO")
        writeoff_id = store.execute(
            "INSERT INTO legacies_writeoffs (code, estate_id, proposer,"
            " amount_cents, reason, status, proposed_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'proposed', ?, ?)",
            (code, estate["id"], actor, amount, reason, on.isoformat(), now_iso()),
        )
        store.audit(
            actor,
            "legacies.writeoff.propose",
            "legacies_writeoffs",
            writeoff_id,
            {"code": code, "estate": estate["code"], "amount_cents": amount},
        )
        return _writeoff_view(store, get_writeoff(store, writeoff_id))


def _decide_writeoff(
    store: Store,
    actor: str | None,
    ref: Ref,
    decision: str,
    reason: str,
    on: date | None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if decision == "rejected":
        reason = require_text(reason, what="rejection reason", max_len=500)
    with store.write():
        row = get_writeoff(store, ref)
        if row["status"] != "proposed":
            raise ConflictError(f"write-off {row['code']} is already {row['status']}")
        if actor.strip().lower() == str(row["proposer"]).strip().lower():
            raise ConflictError(
                "the proposer cannot decide their own write-off; a"
                " second person must approve or reject it"
            )
        if on.isoformat() < str(row["proposed_on"]):
            raise ValidationError("a proposal cannot be decided before it is made")
        estate = get_estate(store, int(row["estate_id"]))
        if decision == "approved":
            if estate["status"] not in ("administering", "distributing"):
                raise ConflictError(
                    f"estate {estate['code']} is {estate['status']}; the"
                    " write-off cannot close it from there"
                )
            totals = _estate_totals(store, int(estate["id"]))
            if totals["unallocated_cents"] != 0:
                raise ConflictError(
                    "the net balance is no longer fully allocated; the"
                    " write-off must be re-proposed on current figures"
                )
            if int(row["amount_cents"]) > _shortfall_cents(store, estate):
                raise ConflictError(
                    "the shortfall has shrunk since proposal; the"
                    " write-off must be re-proposed on current figures"
                )
        store.execute(
            "UPDATE legacies_writeoffs SET status = ?, approver = ?,"
            " decision_reason = ?, decided_on = ? WHERE id = ?",
            (decision, actor, reason.strip()[:500], on.isoformat(), row["id"]),
        )
        if decision == "approved":
            store.execute(
                "UPDATE legacies_estates SET status = 'closed',"
                " status_since = ?, closed_on = ?, close_reason = ?,"
                " written_off_cents = written_off_cents + ? WHERE id = ?",
                (
                    on.isoformat(),
                    on.isoformat(),
                    f"write-off {row['code']}: {row['reason']}"[:500],
                    row["amount_cents"],
                    estate["id"],
                ),
            )
        store.audit(
            actor,
            f"legacies.writeoff.{decision}",
            "legacies_writeoffs",
            int(row["id"]),
            {
                "code": row["code"],
                "estate": estate["code"],
                "proposer": row["proposer"],
            },
        )
        return _writeoff_view(store, get_writeoff(store, int(row["id"])))


def approve_writeoff(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    return _decide_writeoff(store, actor, ref, "approved", reason, on)


def reject_writeoff(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    return _decide_writeoff(store, actor, ref, "rejected", reason, on)


def list_writeoffs(
    store: Store,
    *,
    status: str | None = None,
    estate_ref: Ref | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        require_choice(status, ("proposed", "approved", "rejected"), "status")
        clauses.append("status = ?")
        params.append(status)
    if estate_ref is not None:
        clauses.append("estate_id = ?")
        params.append(int(get_estate(store, estate_ref)["id"]))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM legacies_writeoffs{where}"  # noqa: S608
        " ORDER BY proposed_on, code",
        tuple(params),
    )
    return [_writeoff_view(store, row) for row in rows]


def show_estate(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    row = get_estate(store, ref)
    view = _estate_view(store, row, on)
    view["receipts"] = list_receipts(store, estate_ref=int(row["id"]))
    view["costs"] = list_costs(store, estate_ref=int(row["id"]))
    view["allocations"] = list_allocations(store, estate_ref=int(row["id"]))
    view["recognitions"] = list_recognitions(store, estate_ref=int(row["id"]))
    view["writeoffs"] = list_writeoffs(store, estate_ref=int(row["id"]))
    return view


# ---------------------------------------------------------------- reports


def due_list(
    store: Store,
    *,
    stale_probate_days: int = STALE_PROBATE_DAYS,
    on: date | None = None,
) -> dict[str, Any]:
    on = on or date.today()
    stale_probate_days = require_int_range(
        stale_probate_days, what="stale_probate_days", low=1, high=3650
    )
    estates = list_estates(store, on=on)
    stale_probate = [
        {
            "estate": e["code"],
            "deceased_name": e["deceased_name"],
            "probate_applied_on": e["probate_applied_on"],
            "days_in_probate": e["days_in_status"],
            "expected_cents": e["expected_cents"],
        }
        for e in estates
        if e["status"] == "probate" and e["days_in_status"] > stale_probate_days
    ]
    stale_notified = [
        {
            "estate": e["code"],
            "deceased_name": e["deceased_name"],
            "notified_on": e["notified_on"],
            "days_notified": e["days_in_status"],
        }
        for e in estates
        if e["stale_notified"]
    ]
    unacknowledged = [
        {
            "estate": e["code"],
            "deceased_name": e["deceased_name"],
            "executor_name": e["executor_name"],
            "notified_on": e["notified_on"],
            "days_waiting": (on - date.fromisoformat(str(e["notified_on"]))).days,
        }
        for e in estates
        if e["acknowledgement_due"]
    ]
    contested = [
        {
            "estate": e["code"],
            "deceased_name": e["deceased_name"],
            "contested_from": e["contested_from"],
            "contested_on": e["contested_on"],
            "days_contested": e["days_in_status"],
            "expected_cents": e["expected_cents"],
        }
        for e in estates
        if e["status"] == "contested"
    ]
    unallocated = [
        {
            "estate": e["code"],
            "deceased_name": e["deceased_name"],
            "restriction_category": e["restriction_category"],
            "unallocated_cents": e["unallocated_cents"],
        }
        for e in estates
        if e["status"] == "distributing" and e["unallocated_cents"] > 0
    ]
    unconfirmed = [
        {
            "pledge": p["code"],
            "supporter_name": p["supporter_name"],
            "pledged_on": p["pledged_on"],
            "age_days": p["age_days"],
            "estimated_cents": p["estimated_cents"],
        }
        for p in list_pledges(store, status="pledged", on=on)
        if p["unconfirmed_stale"]
    ]
    pending_writeoffs = [
        {
            "writeoff": w["code"],
            "estate": w["estate"],
            "proposer": w["proposer"],
            "amount_cents": w["amount_cents"],
            "proposed_on": w["proposed_on"],
        }
        for w in list_writeoffs(store, status="proposed")
    ]
    return {
        "on": on.isoformat(),
        "stale_probate_days": stale_probate_days,
        "stale_in_probate": stale_probate,
        "stale_notified": stale_notified,
        "unacknowledged_executors": unacknowledged,
        "contested_estates": contested,
        "unallocated_balances": unallocated,
        "unconfirmed_pledges": unconfirmed,
        "pending_writeoffs": pending_writeoffs,
        "count": (
            len(stale_probate)
            + len(stale_notified)
            + len(unacknowledged)
            + len(contested)
            + len(unallocated)
            + len(unconfirmed)
            + len(pending_writeoffs)
        ),
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    pledges = list_pledges(store, on=on)
    live_pledges = [p for p in pledges if p["status"] in ("pledged", "confirmed")]
    pledges_by_status: dict[str, int] = {}
    for pledge in pledges:
        pledges_by_status[pledge["status"]] = (
            pledges_by_status.get(pledge["status"], 0) + 1
        )
    estates = list_estates(store, on=on)
    estates_by_status: dict[str, int] = {}
    for estate in estates:
        estates_by_status[estate["status"]] = (
            estates_by_status.get(estate["status"], 0) + 1
        )
    open_estates = [e for e in estates if e["status"] != "closed"]
    # Restricted balances: net received money still held for each
    # category, plus what live allocations in that category hold
    # unspent.  Unrestricted estates report under their own heading.
    restricted: dict[str, dict[str, int]] = {}
    for category in RESTRICTIONS:
        held = [e for e in estates if e["restriction_category"] == category]
        restricted[category] = {
            "estates": len(held),
            "received_cents": sum(int(e["received_cents"]) for e in held),
            "unallocated_cents": sum(int(e["unallocated_cents"]) for e in held),
            "allocated_unspent_cents": sum(
                int(e["unspent_allocated_cents"]) for e in held
            ),
            "spent_cents": sum(int(e["spent_cents"]) for e in held),
        }
    by_category: dict[str, dict[str, int]] = {}
    for category in FUND_CATEGORIES:
        allocations = list_allocations(store, category=category)
        live = [a for a in allocations if a["status"] != "released"]
        by_category[category] = {
            "allocations": len(live),
            "allocated_cents": sum(int(a["amount_cents"]) for a in live),
            "spent_cents": sum(int(a["spent_cents"]) for a in live),
            "remaining_cents": sum(int(a["remaining_cents"]) for a in live),
        }
    return {
        "on": on.isoformat(),
        "pledges": len(pledges),
        "pledges_by_status": pledges_by_status,
        "pledged_estimated_cents": sum(int(p["estimated_cents"]) for p in live_pledges),
        "pledged_estimated": format_money(
            sum(int(p["estimated_cents"]) for p in live_pledges)
        ),
        "confirmed_estimated_cents": sum(
            int(p["estimated_cents"]) for p in pledges if p["status"] == "confirmed"
        ),
        "estates": len(estates),
        "estates_by_status": estates_by_status,
        "expected_open_cents": sum(int(e["expected_cents"]) for e in open_estates),
        "final_entitlement_cents": sum(
            int(e["final_entitlement_cents"] or 0) for e in estates
        ),
        "received_cents": sum(int(e["received_cents"]) for e in estates),
        "interim_received_cents": sum(
            int(e["interim_received_cents"]) for e in estates
        ),
        "costs_cents": sum(int(e["costs_cents"]) for e in estates),
        "net_received_cents": sum(int(e["net_received_cents"]) for e in estates),
        "allocated_cents": sum(int(e["allocated_cents"]) for e in estates),
        "spent_cents": sum(int(e["spent_cents"]) for e in estates),
        "unallocated_cents": sum(int(e["unallocated_cents"]) for e in estates),
        "written_off_cents": sum(int(e["written_off_cents"]) for e in estates),
        "restricted_balances": restricted,
        "allocations_by_category": by_category,
        "stale_in_probate": [e["code"] for e in estates if e["stale_in_probate"]],
        "contested_estates": [e["code"] for e in estates if e["status"] == "contested"],
        "unacknowledged_executors": [
            e["code"] for e in estates if e["acknowledgement_due"]
        ],
        "pending_writeoffs": len(list_writeoffs(store, status="proposed")),
    }
