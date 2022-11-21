"""Fundraising appeals: the boiler fund, the station roof, the bridge.

An appeal is a promise with a number and a date: raise this much by
then, for this purpose, or the money goes back.  Donors pledge
first and pay second, so the book always knows the difference
between promised and banked.  A pledge may carry Gift Aid (a named
donor only -- the taxman does not reclaim on "anonymous"), and a
sponsor may match paid pledges at a stated percentage up to a cap,
snapshotted pledge by pledge as the money lands so later payments
cannot rewrite earlier matching.

Closing is arithmetic, not opinion: paid pledges plus Gift Aid
reclaim plus matched money against the target decides succeeded or
failed.  A failed appeal refunds every paid pledge in full, one
recorded refund at a time; a succeeded one refunds nothing.  An
appeal with money banked cannot simply be cancelled out of
existence -- it closes, and if it failed, it pays the money back.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .errors import ConflictError, NotFoundError, ValidationError
from .membership import GIFT_AID_PERCENT, get_member
from .mutations import require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import (
    format_money,
    normalize_code,
    require_int_range,
    require_text,
)

PURPOSES = ("locomotive", "rolling_stock", "station", "track", "general")
STATUSES = ("draft", "open", "succeeded", "failed", "cancelled")
PLEDGE_STATUSES = ("pledged", "paid", "cancelled", "refunded")
METHODS = ("cash", "card", "cheque", "transfer")
# Unpaid pledges older than this are chased.
CHASE_DAYS = 14


def get_appeal(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "appeals", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such appeal: {ref!r}")
    return row


def _pledge_row(store: Store, pledge_id: int) -> dict[str, Any]:
    row = store.one("SELECT * FROM appeal_pledges WHERE id = ?", (pledge_id,))
    if row is None:  # pragma: no cover - just inserted/loaded
        raise NotFoundError(f"no such pledge: {pledge_id}")
    return row


def get_pledge(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "appeal_pledges",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such pledge: {ref!r}")
    return row


def _totals(store: Store, appeal_id: int) -> dict[str, int]:
    rows = store.all("SELECT * FROM appeal_pledges WHERE appeal_id = ?", (appeal_id,))
    pledged = sum(int(r["amount_cents"]) for r in rows if r["status"] == "pledged")
    paid_rows = [r for r in rows if r["status"] == "paid"]
    paid = sum(int(r["amount_cents"]) for r in paid_rows)
    gift_aid_base = sum(int(r["amount_cents"]) for r in paid_rows if r["gift_aid"])
    reclaim = gift_aid_base * GIFT_AID_PERCENT // 100
    matched = sum(int(r["matched_cents"]) for r in paid_rows)
    refunded = sum(int(r["amount_cents"]) for r in rows if r["status"] == "refunded")
    return {
        "pledged_cents": pledged,
        "paid_cents": paid,
        "gift_aid_reclaim_cents": reclaim,
        "matched_cents": matched,
        "raised_cents": paid + reclaim + matched,
        "refunded_cents": refunded,
        "pledges": len(rows),
        "paid_pledges": len(paid_rows),
        "unpaid_pledges": sum(1 for r in rows if r["status"] == "pledged"),
    }


def _view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    totals = _totals(store, int(row["id"]))
    target = int(row["target_cents"])
    return {
        "id": row["id"],
        "code": row["code"],
        "title": row["title"],
        "purpose": row["purpose"],
        "status": row["status"],
        "target_cents": target,
        "target": format_money(target),
        "opens_on": row["opens_on"],
        "closes_on": row["closes_on"],
        "match_percent": row["match_percent"],
        "match_cap_cents": row["match_cap_cents"],
        "closed_on": row["closed_on"] or None,
        "close_reason": row["close_reason"] or None,
        **totals,
        "raised": format_money(totals["raised_cents"]),
        "percent_of_target": round(100 * totals["raised_cents"] / target, 1),
        "remaining_cents": max(0, target - totals["raised_cents"]),
    }


def _pledge_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    appeal = get_appeal(store, int(row["appeal_id"]))
    member = None
    if row["member_id"] is not None:
        member = get_member(store, int(row["member_id"]))["code"]
    return {
        "id": row["id"],
        "code": row["code"],
        "appeal": appeal["code"],
        "donor_name": row["donor_name"],
        "member": member,
        "amount_cents": row["amount_cents"],
        "amount": format_money(int(row["amount_cents"])),
        "gift_aid": bool(row["gift_aid"]),
        "gift_aid_reclaim_cents": (
            int(row["amount_cents"]) * GIFT_AID_PERCENT // 100
            if row["gift_aid"] and row["status"] == "paid"
            else 0
        ),
        "matched_cents": row["matched_cents"],
        "status": row["status"],
        "pledged_on": row["pledged_on"],
        "paid_on": row["paid_on"] or None,
        "method": row["method"] or None,
        "refunded_on": row["refunded_on"] or None,
    }


def create_appeal(
    store: Store,
    actor: str | None,
    *,
    code: str,
    title: str,
    purpose: str,
    target_cents: int,
    opens_on: date,
    closes_on: date,
    match_percent: int = 0,
    match_cap_cents: int = 0,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="appeal code")
    title = require_text(title, what="appeal title")
    if purpose not in PURPOSES:
        raise ValidationError(f"purpose must be one of {', '.join(PURPOSES)}")
    require_int_range(target_cents, what="target_cents", low=1, high=1_000_000_000)
    require_int_range(match_percent, what="match_percent", low=0, high=200)
    require_int_range(
        match_cap_cents, what="match_cap_cents", low=0, high=1_000_000_000
    )
    if closes_on <= opens_on:
        raise ValidationError("an appeal closes after it opens")
    if match_percent and not match_cap_cents:
        raise ValidationError(
            "matched funding names its cap; an uncapped match is a"
            " blank cheque nobody signed"
        )
    if match_cap_cents and not match_percent:
        raise ValidationError("a match cap without a match percentage")
    with store.write():
        try:
            appeal_id = store.execute(
                "INSERT INTO appeals (code, title, purpose,"
                " target_cents, opens_on, closes_on, match_percent,"
                " match_cap_cents, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    title,
                    purpose,
                    target_cents,
                    opens_on.isoformat(),
                    closes_on.isoformat(),
                    match_percent,
                    match_cap_cents,
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(f"appeal code {code} is already in use") from exc
        store.audit(
            actor,
            "appeal.create",
            "appeal",
            appeal_id,
            {"code": code, "target_cents": target_cents},
        )
        return _view(store, get_appeal(store, appeal_id))


def open_appeal(
    store: Store,
    actor: str | None,
    *,
    appeal_ref: str | int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        appeal = get_appeal(store, appeal_ref)
        if appeal["status"] != "draft":
            raise ConflictError(
                f"appeal {appeal['code']} is {appeal['status']};" " only a draft opens"
            )
        if on.isoformat() > str(appeal["closes_on"]):
            raise ConflictError(
                f"appeal {appeal['code']} closed on"
                f" {appeal['closes_on']} before it ever opened;"
                " extend it first"
            )
        store.execute(
            "UPDATE appeals SET status = 'open' WHERE id = ?",
            (appeal["id"],),
        )
        store.audit(
            actor, "appeal.open", "appeal", int(appeal["id"]), {"code": appeal["code"]}
        )
        return _view(store, get_appeal(store, int(appeal["id"])))


def extend_appeal(
    store: Store,
    actor: str | None,
    *,
    appeal_ref: str | int,
    closes_on: date,
    reason: str,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="extension reason")
    with store.write():
        appeal = get_appeal(store, appeal_ref)
        if appeal["status"] not in ("draft", "open"):
            raise ConflictError(
                f"appeal {appeal['code']} is {appeal['status']};"
                " a closed appeal does not reopen by extension"
            )
        if closes_on.isoformat() <= str(appeal["closes_on"]):
            raise ValidationError(
                "an extension moves the closing date later, not"
                f" to {closes_on.isoformat()} from {appeal['closes_on']}"
            )
        store.execute(
            "UPDATE appeals SET closes_on = ? WHERE id = ?",
            (closes_on.isoformat(), appeal["id"]),
        )
        store.audit(
            actor,
            "appeal.extend",
            "appeal",
            int(appeal["id"]),
            {"closes_on": closes_on.isoformat(), "reason": reason},
        )
        return _view(store, get_appeal(store, int(appeal["id"])))


def pledge(
    store: Store,
    actor: str | None,
    *,
    appeal_ref: str | int,
    donor_name: str = "",
    member_ref: str | int | None = None,
    amount_cents: int,
    gift_aid: bool | None = None,
    pledged_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(amount_cents, what="amount_cents", low=1, high=100_000_000)
    pledged_on = pledged_on or date.today()
    with store.write():
        appeal = get_appeal(store, appeal_ref)
        if appeal["status"] != "open":
            raise ConflictError(
                f"appeal {appeal['code']} is {appeal['status']};"
                " pledges land on open appeals"
            )
        if not (
            str(appeal["opens_on"])
            <= pledged_on.isoformat()
            <= str(appeal["closes_on"])
        ):
            raise ConflictError(
                f"appeal {appeal['code']} runs {appeal['opens_on']}"
                f" to {appeal['closes_on']}; a pledge dated"
                f" {pledged_on.isoformat()} is outside it"
            )
        member = None
        if member_ref is not None:
            member = get_member(store, member_ref)
            donor_name = donor_name.strip() or str(member["name"])
            if gift_aid is None:
                gift_aid = bool(member["gift_aid"])
        donor_name = require_text(donor_name, what="donor name", max_len=120)
        if gift_aid and donor_name.lower() == "anonymous":
            raise ValidationError(
                "Gift Aid needs a named taxpayer; anonymous money" " reclaims nothing"
            )
        code = next_code(store, "appeal_pledges", "PLG")
        pledge_id = store.execute(
            "INSERT INTO appeal_pledges (code, appeal_id, member_id,"
            " donor_name, amount_cents, gift_aid, pledged_on,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                appeal["id"],
                member["id"] if member else None,
                donor_name,
                amount_cents,
                int(bool(gift_aid)),
                pledged_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "appeal.pledge",
            "appeal",
            int(appeal["id"]),
            {"code": code, "amount_cents": amount_cents},
        )
        return _pledge_view(store, _pledge_row(store, pledge_id))


def pay_pledge(
    store: Store,
    actor: str | None,
    *,
    pledge_ref: str | int,
    amount_cents: int,
    method: str,
    paid_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if method not in METHODS:
        raise ValidationError(f"method must be one of {', '.join(METHODS)}")
    paid_on = paid_on or date.today()
    with store.write():
        row = get_pledge(store, pledge_ref)
        if row["status"] != "pledged":
            raise ConflictError(
                f"pledge {row['code']} is {row['status']};"
                " only a live pledge is paid"
            )
        if amount_cents != int(row["amount_cents"]):
            raise ValidationError(
                f"pledge {row['code']} is for"
                f" {format_money(int(row['amount_cents']))}; payment"
                " settles it exactly or the pledge is re-made"
            )
        if paid_on.isoformat() < str(row["pledged_on"]):
            raise ValidationError("a pledge is not paid before it is made")
        appeal = get_appeal(store, int(row["appeal_id"]))
        if appeal["status"] not in ("open", "succeeded", "failed"):
            raise ConflictError(
                f"appeal {appeal['code']} is {appeal['status']};"
                " its pledges no longer take money"
            )
        if appeal["status"] != "open":
            raise ConflictError(
                f"appeal {appeal['code']} has closed"
                f" ({appeal['status']}); unpaid pledges lapse"
            )
        matched = 0
        if int(appeal["match_percent"]):
            already = _totals(store, int(appeal["id"]))["matched_cents"]
            room = int(appeal["match_cap_cents"]) - already
            matched = max(
                0,
                min(
                    room,
                    amount_cents * int(appeal["match_percent"]) // 100,
                ),
            )
        store.execute(
            "UPDATE appeal_pledges SET status = 'paid', paid_on = ?,"
            " method = ?, matched_cents = ? WHERE id = ?",
            (paid_on.isoformat(), method, matched, row["id"]),
        )
        store.audit(
            actor,
            "appeal.pledge_pay",
            "appeal",
            int(appeal["id"]),
            {"code": row["code"], "matched_cents": matched},
        )
        return _pledge_view(store, _pledge_row(store, int(row["id"])))


def cancel_pledge(
    store: Store,
    actor: str | None,
    *,
    pledge_ref: str | int,
    reason: str,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="cancellation reason")
    with store.write():
        row = get_pledge(store, pledge_ref)
        if row["status"] != "pledged":
            raise ConflictError(
                f"pledge {row['code']} is {row['status']}; paid"
                " money is refunded through the appeal, not"
                " cancelled away"
            )
        store.execute(
            "UPDATE appeal_pledges SET status = 'cancelled'" " WHERE id = ?",
            (row["id"],),
        )
        store.audit(
            actor,
            "appeal.pledge_cancel",
            "appeal",
            int(row["appeal_id"]),
            {"code": row["code"], "reason": reason},
        )
        return _pledge_view(store, _pledge_row(store, int(row["id"])))


def close_appeal(
    store: Store,
    actor: str | None,
    *,
    appeal_ref: str | int,
    on: date | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Close and let the arithmetic decide succeeded or failed."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        appeal = get_appeal(store, appeal_ref)
        if appeal["status"] != "open":
            raise ConflictError(
                f"appeal {appeal['code']} is {appeal['status']};"
                " only an open appeal closes"
            )
        totals = _totals(store, int(appeal["id"]))
        reached = totals["raised_cents"] >= int(appeal["target_cents"])
        if not reached and on.isoformat() <= str(appeal["closes_on"]) and not force:
            raise ConflictError(
                f"appeal {appeal['code']} runs to"
                f" {appeal['closes_on']} and is at"
                f" {format_money(totals['raised_cents'])} of"
                f" {format_money(int(appeal['target_cents']))};"
                " it closes early only on success, or with force"
            )
        status = "succeeded" if reached else "failed"
        reason = (
            f"raised {format_money(totals['raised_cents'])} of"
            f" {format_money(int(appeal['target_cents']))}"
        )
        store.execute(
            "UPDATE appeals SET status = ?, closed_on = ?,"
            " close_reason = ? WHERE id = ?",
            (status, on.isoformat(), reason, appeal["id"]),
        )
        store.audit(
            actor,
            f"appeal.{status}",
            "appeal",
            int(appeal["id"]),
            {"code": appeal["code"], "raised_cents": totals["raised_cents"]},
        )
        return _view(store, get_appeal(store, int(appeal["id"])))


def cancel_appeal(
    store: Store,
    actor: str | None,
    *,
    appeal_ref: str | int,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="cancellation reason")
    on = on or date.today()
    with store.write():
        appeal = get_appeal(store, appeal_ref)
        if appeal["status"] not in ("draft", "open"):
            raise ConflictError(f"appeal {appeal['code']} is {appeal['status']}")
        totals = _totals(store, int(appeal["id"]))
        if totals["paid_cents"]:
            raise ConflictError(
                f"appeal {appeal['code']} has"
                f" {format_money(totals['paid_cents'])} banked; it"
                " closes as failed and refunds, it does not vanish"
            )
        store.execute(
            "UPDATE appeals SET status = 'cancelled', closed_on = ?,"
            " close_reason = ? WHERE id = ?",
            (on.isoformat(), reason, appeal["id"]),
        )
        store.audit(
            actor,
            "appeal.cancel",
            "appeal",
            int(appeal["id"]),
            {"code": appeal["code"], "reason": reason},
        )
        return _view(store, get_appeal(store, int(appeal["id"])))


def refund_pledge(
    store: Store,
    actor: str | None,
    *,
    pledge_ref: str | int,
    refunded_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    refunded_on = refunded_on or date.today()
    with store.write():
        row = get_pledge(store, pledge_ref)
        appeal = get_appeal(store, int(row["appeal_id"]))
        if appeal["status"] != "failed":
            raise ConflictError(
                f"appeal {appeal['code']} is {appeal['status']};"
                " refunds belong to failed appeals"
            )
        if row["status"] != "paid":
            raise ConflictError(
                f"pledge {row['code']} is {row['status']}; only" " paid pledges refund"
            )
        if refunded_on.isoformat() < str(appeal["closed_on"]):
            raise ValidationError("the refund predates the appeal failing")
        store.execute(
            "UPDATE appeal_pledges SET status = 'refunded',"
            " refunded_on = ? WHERE id = ?",
            (refunded_on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "appeal.refund",
            "appeal",
            int(appeal["id"]),
            {"code": row["code"], "amount_cents": int(row["amount_cents"])},
        )
        return _pledge_view(store, _pledge_row(store, int(row["id"])))


def list_appeals(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    rows = store.all("SELECT * FROM appeals ORDER BY closes_on, code")
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    return [_view(store, r) for r in rows]


def show_appeal(store: Store, ref: str | int) -> dict[str, Any]:
    appeal = get_appeal(store, ref)
    view = _view(store, appeal)
    view["pledge_list"] = [
        _pledge_view(store, r)
        for r in store.all(
            "SELECT * FROM appeal_pledges WHERE appeal_id = ?"
            " ORDER BY pledged_on, id",
            (appeal["id"],),
        )
    ]
    return view


def chase_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    """Unpaid pledges to chase, refunds owed, appeals closing soon."""
    on = on or date.today()
    stale_before = (on - timedelta(days=CHASE_DAYS)).isoformat()
    unpaid = [
        _pledge_view(store, r)
        for r in store.all(
            "SELECT p.* FROM appeal_pledges p"
            " JOIN appeals a ON a.id = p.appeal_id"
            " WHERE p.status = 'pledged' AND a.status = 'open'"
            " AND p.pledged_on <= ? ORDER BY p.pledged_on",
            (stale_before,),
        )
    ]
    refunds_owed = [
        _pledge_view(store, r)
        for r in store.all(
            "SELECT p.* FROM appeal_pledges p"
            " JOIN appeals a ON a.id = p.appeal_id"
            " WHERE p.status = 'paid' AND a.status = 'failed'"
            " ORDER BY p.pledged_on"
        )
    ]
    closing_soon = [
        _view(store, r)
        for r in store.all(
            "SELECT * FROM appeals WHERE status = 'open'"
            " AND closes_on BETWEEN ? AND ? ORDER BY closes_on",
            (on.isoformat(), (on + timedelta(days=30)).isoformat()),
        )
    ]
    return {
        "on": on.isoformat(),
        "unpaid_pledges": unpaid,
        "refunds_owed": refunds_owed,
        "refunds_owed_cents": sum(int(p["amount_cents"]) for p in refunds_owed),
        "closing_soon": closing_soon,
    }


def appeals_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT * FROM appeals WHERE opens_on <= ?" " AND closes_on >= ? ORDER BY code",
        (to_date.isoformat(), from_date.isoformat()),
    )
    views = [_view(store, r) for r in rows]
    by_purpose: dict[str, dict[str, Any]] = {}
    for view in views:
        bucket = by_purpose.setdefault(
            str(view["purpose"]),
            {
                "purpose": view["purpose"],
                "appeals": 0,
                "succeeded": 0,
                "failed": 0,
                "raised_cents": 0,
                "target_cents": 0,
            },
        )
        bucket["appeals"] += 1
        if view["status"] in ("succeeded", "failed"):
            bucket[str(view["status"])] += 1
        bucket["raised_cents"] += int(view["raised_cents"])
        bucket["target_cents"] += int(view["target_cents"])
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "appeals": len(views),
        "open": sum(1 for v in views if v["status"] == "open"),
        "succeeded": sum(1 for v in views if v["status"] == "succeeded"),
        "failed": sum(1 for v in views if v["status"] == "failed"),
        "raised_cents": sum(int(v["raised_cents"]) for v in views),
        "gift_aid_reclaim_cents": sum(int(v["gift_aid_reclaim_cents"]) for v in views),
        "matched_cents": sum(int(v["matched_cents"]) for v in views),
        "refunded_cents": sum(int(v["refunded_cents"]) for v in views),
        "by_purpose": sorted(by_purpose.values(), key=lambda b: b["purpose"]),
    }
